from typing import Optional, List
from datetime import datetime, timedelta
import os
import base64
import json
import httpx

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, HTTPException, Depends, UploadFile, File, Form
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session, select, SQLModel
from sqlalchemy import text
import bcrypt as _bcrypt
from jose import jwt, JWTError

from .database import engine, init_db
from .models import User, Trip, Experience, Like, Follow, Comment, ExperienceComment, ExperienceReaction, Business, ProOffer, Booking, Notification, Bookmark, Message, Expense, ChecklistItem, Story, SUBSCRIPTION_PRICE

SECRET_KEY = os.getenv("SECRET_KEY", "wanderlust-secret-2024")
ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = 24 * 7
_raw_key = os.getenv("GOOGLE_PLACES_API_KEY", "")
GOOGLE_PLACES_API_KEY = _raw_key if (_raw_key and not _raw_key.startswith("VOTRE_")) else ""

init_db()

# ─── Auth helpers ─────────────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    return _bcrypt.hashpw(plain.encode(), _bcrypt.gensalt()).decode()

def verify_password(plain: str, hashed: str) -> bool:
    return _bcrypt.checkpw(plain.encode(), hashed.encode())

def make_token(username: str) -> str:
    exp = datetime.utcnow() + timedelta(hours=TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": username, "exp": exp}, SECRET_KEY, algorithm=ALGORITHM)

bearer_scheme = HTTPBearer(auto_error=False)

def current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme)) -> Optional[User]:
    if not creds:
        return None
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        if not username:
            return None
        with Session(engine) as s:
            return s.exec(select(User).where(User.username == username)).first()
    except JWTError:
        return None

def require_user(user: Optional[User] = Depends(current_user)) -> User:
    if not user:
        raise HTTPException(status_code=401, detail="Non authentifié")
    return user

# ─── Notification helper ──────────────────────────────────────────────────────

def _notify(s: Session, user_id: int, actor_id: Optional[int], type: str, message: str,
            trip_id: Optional[int] = None, experience_id: Optional[int] = None, booking_id: Optional[int] = None):
    if user_id == actor_id:
        return   # ne pas notifier soi-même
    n = Notification(user_id=user_id, actor_id=actor_id, type=type, message=message,
                     trip_id=trip_id, experience_id=experience_id, booking_id=booking_id)
    s.add(n)

# ─── App ──────────────────────────────────────────────────────────────────────

app = FastAPI(title="Wanderlust API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health")
def health():
    return {"status": "ok"}

# ─── Auth ─────────────────────────────────────────────────────────────────────

class LoginRequest(SQLModel):
    username: str
    password: str

class RegisterRequest(SQLModel):
    username: str
    email: str
    password: str
    full_name: Optional[str] = None

class UpdateProfileRequest(SQLModel):
    full_name: Optional[str] = None
    bio: Optional[str] = None
    avatar_url: Optional[str] = None

@app.post("/auth/register")
def register(req: RegisterRequest):
    with Session(engine) as s:
        if s.exec(select(User).where(User.username == req.username)).first():
            raise HTTPException(status_code=400, detail="Nom d'utilisateur déjà pris")
        if s.exec(select(User).where(User.email == req.email)).first():
            raise HTTPException(status_code=400, detail="Email déjà utilisé")
        u = User(
            username=req.username,
            email=req.email,
            full_name=req.full_name or req.username,
            hashed_password=hash_password(req.password),
        )
        s.add(u)
        s.commit()
        s.refresh(u)
        return {"access_token": make_token(u.username), "user": _user_dict(u)}

@app.post("/auth/login")
def login(req: LoginRequest):
    with Session(engine) as s:
        u = s.exec(select(User).where(User.username == req.username)).first()
    if not u or not verify_password(req.password, u.hashed_password):
        raise HTTPException(status_code=401, detail="Identifiants incorrects")
    return {"access_token": make_token(u.username), "user": _user_dict(u)}

@app.get("/auth/me")
def me(user: User = Depends(require_user)):
    return _user_dict(user)

@app.put("/auth/me")
def update_me(req: UpdateProfileRequest, user: User = Depends(require_user)):
    with Session(engine) as s:
        u = s.get(User, user.id)
        if req.full_name is not None:
            u.full_name = req.full_name
        if req.bio is not None:
            u.bio = req.bio
        if req.avatar_url is not None:
            u.avatar_url = req.avatar_url
        s.add(u)
        s.commit()
        s.refresh(u)
        return _user_dict(u)

def _user_dict(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "email": u.email,
        "full_name": u.full_name,
        "bio": u.bio,
        "avatar_url": u.avatar_url,
        "countries_visited": u.countries_visited,
        "created_at": u.created_at,
    }

# ─── Users ────────────────────────────────────────────────────────────────────

@app.get("/users/{username}")
def get_user_profile(username: str, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        u = s.exec(select(User).where(User.username == username)).first()
        if not u:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable")
        trip_count = len(s.exec(select(Trip).where(Trip.user_id == u.id, Trip.is_public == True)).all())
        followers = len(s.exec(select(Follow).where(Follow.following_id == u.id)).all())
        following = len(s.exec(select(Follow).where(Follow.follower_id == u.id)).all())
        is_following = False
        if user:
            is_following = bool(s.exec(select(Follow).where(Follow.follower_id == user.id, Follow.following_id == u.id)).first())
        return {
            **_user_dict(u),
            "trip_count": trip_count,
            "followers": followers,
            "following": following,
            "is_following": is_following,
        }

@app.post("/users/{username}/follow")
def follow_user(username: str, user: User = Depends(require_user)):
    with Session(engine) as s:
        target = s.exec(select(User).where(User.username == username)).first()
        if not target:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable")
        if target.id == user.id:
            raise HTTPException(status_code=400, detail="Impossible de se suivre soi-même")
        existing = s.exec(select(Follow).where(Follow.follower_id == user.id, Follow.following_id == target.id)).first()
        if existing:
            s.delete(existing)
            s.commit()
            return {"following": False}
        f = Follow(follower_id=user.id, following_id=target.id)
        s.add(f)
        _notify(s, target.id, user.id, "follow", f"{user.username} a commencé à te suivre")
        s.commit()
        return {"following": True}

# ─── Trips ────────────────────────────────────────────────────────────────────

class TripCreate(SQLModel):
    title: str
    description: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    cover_image: Optional[str] = None
    is_public: bool = True

@app.post("/trips/")
def create_trip(trip: TripCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        t = Trip(user_id=user.id, **trip.model_dump())
        s.add(t)
        # update countries count
        if trip.country:
            u = s.get(User, user.id)
            existing_trips = s.exec(select(Trip).where(Trip.user_id == user.id, Trip.country == trip.country)).all()
            if len(existing_trips) == 0:
                u.countries_visited = (u.countries_visited or 0) + 1
                s.add(u)
        s.commit()
        s.refresh(t)
        return _trip_dict(t, s, user.id)

@app.get("/trips/")
def list_trips(
    username: Optional[str] = None,
    public_only: bool = False,
    user: Optional[User] = Depends(current_user),
):
    with Session(engine) as s:
        q = select(Trip)
        if username:
            u = s.exec(select(User).where(User.username == username)).first()
            if u:
                q = q.where(Trip.user_id == u.id)
        if public_only or not user:
            q = q.where(Trip.is_public == True)
        trips = s.exec(q.order_by(Trip.created_at.desc())).all()
        uid = user.id if user else None
        return [_trip_dict(t, s, uid) for t in trips]

@app.get("/trips/{trip_id}")
def get_trip(trip_id: int, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        t = s.get(Trip, trip_id)
        if not t:
            raise HTTPException(status_code=404, detail="Voyage introuvable")
        if not t.is_public and (not user or user.id != t.user_id):
            raise HTTPException(status_code=403, detail="Accès refusé")
        # increment views
        t.views_count = (t.views_count or 0) + 1
        s.add(t)
        s.commit()
        s.refresh(t)
        uid = user.id if user else None
        return _trip_dict(t, s, uid)

@app.put("/trips/{trip_id}")
def update_trip(trip_id: int, trip_in: TripCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        t = s.get(Trip, trip_id)
        if not t or t.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        for k, v in trip_in.model_dump().items():
            setattr(t, k, v)
        s.add(t)
        s.commit()
        s.refresh(t)
        return _trip_dict(t, s, user.id)

@app.delete("/trips/{trip_id}")
def delete_trip(trip_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        t = s.get(Trip, trip_id)
        if not t or t.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        for exp in s.exec(select(Experience).where(Experience.trip_id == trip_id)).all():
            s.delete(exp)
        for like in s.exec(select(Like).where(Like.trip_id == trip_id)).all():
            s.delete(like)
        for c in s.exec(select(Comment).where(Comment.trip_id == trip_id)).all():
            s.delete(c)
        s.delete(t)
        s.commit()
        return {"ok": True}

@app.post("/trips/{trip_id}/like")
def like_trip(trip_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        t = s.get(Trip, trip_id)
        if not t:
            raise HTTPException(status_code=404, detail="Voyage introuvable")
        existing = s.exec(select(Like).where(Like.user_id == user.id, Like.trip_id == trip_id)).first()
        if existing:
            s.delete(existing)
            t.likes_count = max(0, (t.likes_count or 0) - 1)
            s.add(t)
            s.commit()
            return {"liked": False, "likes_count": t.likes_count}
        lk = Like(user_id=user.id, trip_id=trip_id)
        s.add(lk)
        t.likes_count = (t.likes_count or 0) + 1
        s.add(t)
        _notify(s, t.user_id, user.id, "like", f"{user.username} a aimé ton voyage « {t.title} »", trip_id=trip_id)
        s.commit()
        return {"liked": True, "likes_count": t.likes_count}

def _trip_dict(t: Trip, s: Session, current_user_id: Optional[int]) -> dict:
    author = s.get(User, t.user_id)
    liked = False
    bookmarked = False
    if current_user_id:
        liked = bool(s.exec(select(Like).where(Like.user_id == current_user_id, Like.trip_id == t.id)).first())
        bookmarked = bool(s.exec(select(Bookmark).where(Bookmark.user_id == current_user_id, Bookmark.trip_id == t.id)).first())
    comments_count = len(s.exec(select(Comment).where(Comment.trip_id == t.id)).all())
    return {
        "id": t.id,
        "title": t.title,
        "description": t.description,
        "country": t.country,
        "city": t.city,
        "lat": t.lat,
        "lng": t.lng,
        "start_date": t.start_date,
        "end_date": t.end_date,
        "cover_image": t.cover_image,
        "is_public": t.is_public,
        "created_at": t.created_at,
        "likes_count": t.likes_count,
        "views_count": t.views_count,
        "comments_count": comments_count,
        "liked": liked,
        "bookmarked": bookmarked,
        "author": {"id": author.id, "username": author.username, "full_name": author.full_name, "avatar_url": author.avatar_url} if author else None,
    }

# ─── Experiences ──────────────────────────────────────────────────────────────

class ExperienceCreate(SQLModel):
    title: str
    description: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    location_name: Optional[str] = None
    rating: Optional[float] = None
    category: Optional[str] = None
    photo: Optional[str] = None

@app.post("/trips/{trip_id}/experiences/")
def create_experience(trip_id: int, exp: ExperienceCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        t = s.get(Trip, trip_id)
        if not t or t.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        e = Experience(trip_id=trip_id, user_id=user.id, **exp.model_dump())
        s.add(e)
        s.commit()
        s.refresh(e)
        return e

@app.get("/trips/{trip_id}/experiences/")
def list_experiences(trip_id: int):
    with Session(engine) as s:
        exps = s.exec(select(Experience).where(Experience.trip_id == trip_id).order_by(Experience.created_at)).all()
        return exps

@app.delete("/trips/{trip_id}/experiences/{exp_id}")
def delete_experience(trip_id: int, exp_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        e = s.get(Experience, exp_id)
        if not e or e.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        # cascade delete reactions and comments
        for r in s.exec(select(ExperienceReaction).where(ExperienceReaction.experience_id == exp_id)).all():
            s.delete(r)
        for c in s.exec(select(ExperienceComment).where(ExperienceComment.experience_id == exp_id)).all():
            s.delete(c)
        s.delete(e)
        s.commit()
        return {"ok": True}


# ─── Experience reactions ──────────────────────────────────────────────────────

ALLOWED_EMOJIS = {"❤️", "🔥", "😍", "😂", "👏", "🙏", "💯", "😮", "😢", "🤩"}

@app.post("/experiences/{exp_id}/react")
def react_to_experience(exp_id: int, emoji: str, user: User = Depends(require_user)):
    if emoji not in ALLOWED_EMOJIS:
        raise HTTPException(status_code=400, detail="Emoji non autorisé")
    with Session(engine) as s:
        existing = s.exec(
            select(ExperienceReaction).where(
                ExperienceReaction.experience_id == exp_id,
                ExperienceReaction.user_id == user.id,
                ExperienceReaction.emoji == emoji,
            )
        ).first()
        if existing:
            # toggle off
            s.delete(existing)
            s.commit()
            return {"reacted": False, "emoji": emoji, **_reaction_counts(exp_id, s)}
        r = ExperienceReaction(experience_id=exp_id, user_id=user.id, emoji=emoji)
        s.add(r)
        s.commit()
        return {"reacted": True, "emoji": emoji, **_reaction_counts(exp_id, s)}

@app.get("/experiences/{exp_id}/reactions")
def get_reactions(exp_id: int, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        rows = s.exec(select(ExperienceReaction).where(ExperienceReaction.experience_id == exp_id)).all()
        counts: dict[str, int] = {}
        for r in rows:
            counts[r.emoji] = counts.get(r.emoji, 0) + 1
        my_reactions: list[str] = []
        if user:
            my_reactions = [r.emoji for r in rows if r.user_id == user.id]
        return {"counts": counts, "my_reactions": my_reactions}

def _reaction_counts(exp_id: int, s: Session) -> dict:
    rows = s.exec(select(ExperienceReaction).where(ExperienceReaction.experience_id == exp_id)).all()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.emoji] = counts.get(r.emoji, 0) + 1
    return {"counts": counts}


# ─── Experience comments ──────────────────────────────────────────────────────

class ExpCommentCreate(SQLModel):
    content: str

@app.post("/experiences/{exp_id}/comments")
def add_exp_comment(exp_id: int, req: ExpCommentCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        c = ExperienceComment(experience_id=exp_id, user_id=user.id, content=req.content)
        s.add(c)
        s.commit()
        s.refresh(c)
        author = s.get(User, user.id)
        return {
            "id": c.id,
            "content": c.content,
            "created_at": c.created_at,
            "author": {"username": author.username, "avatar_url": author.avatar_url, "full_name": author.full_name},
        }

@app.get("/experiences/{exp_id}/comments")
def list_exp_comments(exp_id: int):
    with Session(engine) as s:
        comments = s.exec(select(ExperienceComment).where(ExperienceComment.experience_id == exp_id).order_by(ExperienceComment.created_at)).all()
        result = []
        for c in comments:
            author = s.get(User, c.user_id)
            result.append({
                "id": c.id,
                "content": c.content,
                "created_at": c.created_at,
                "author": {"username": author.username, "avatar_url": author.avatar_url, "full_name": author.full_name} if author else None,
            })
        return result

@app.delete("/experiences/{exp_id}/comments/{comment_id}")
def delete_exp_comment(exp_id: int, comment_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        c = s.get(ExperienceComment, comment_id)
        if not c or c.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        s.delete(c)
        s.commit()
        return {"ok": True}

# ─── Comments ─────────────────────────────────────────────────────────────────

class CommentCreate(SQLModel):
    content: str

@app.post("/trips/{trip_id}/comments/")
def add_comment(trip_id: int, req: CommentCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        c = Comment(trip_id=trip_id, user_id=user.id, content=req.content)
        t = s.get(Trip, trip_id)
        if t:
            _notify(s, t.user_id, user.id, "comment", f"{user.username} a commenté ton voyage « {t.title} »", trip_id=trip_id)
        s.add(c)
        s.commit()
        s.refresh(c)
        author = s.get(User, user.id)
        return {
            "id": c.id,
            "content": c.content,
            "created_at": c.created_at,
            "author": {"username": author.username, "avatar_url": author.avatar_url, "full_name": author.full_name},
        }

@app.get("/trips/{trip_id}/comments/")
def list_comments(trip_id: int):
    with Session(engine) as s:
        comments = s.exec(select(Comment).where(Comment.trip_id == trip_id).order_by(Comment.created_at)).all()
        result = []
        for c in comments:
            author = s.get(User, c.user_id)
            result.append({
                "id": c.id,
                "content": c.content,
                "created_at": c.created_at,
                "author": {"username": author.username, "avatar_url": author.avatar_url, "full_name": author.full_name} if author else None,
            })
        return result

# ─── Feed ─────────────────────────────────────────────────────────────────────

@app.get("/feed")
def get_feed(user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        if user:
            following_ids = [f.following_id for f in s.exec(select(Follow).where(Follow.follower_id == user.id)).all()]
            if following_ids:
                trips = s.exec(
                    select(Trip).where(
                        (Trip.user_id.in_(following_ids)) & (Trip.is_public == True)
                    ).order_by(Trip.created_at.desc()).limit(50)
                ).all()
            else:
                trips = s.exec(select(Trip).where(Trip.is_public == True).order_by(Trip.created_at.desc()).limit(50)).all()
        else:
            trips = s.exec(select(Trip).where(Trip.is_public == True).order_by(Trip.created_at.desc()).limit(50)).all()
        uid = user.id if user else None
        return [_trip_dict(t, s, uid) for t in trips]

@app.get("/explore")
def explore(user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        trips = s.exec(select(Trip).where(Trip.is_public == True).order_by(Trip.likes_count.desc()).limit(50)).all()
        uid = user.id if user else None
        return [_trip_dict(t, s, uid) for t in trips]

# ─── Map ──────────────────────────────────────────────────────────────────────

@app.get("/map/visited")
def map_visited(user: User = Depends(require_user)):
    with Session(engine) as s:
        trips = s.exec(select(Trip).where(Trip.user_id == user.id, Trip.lat != None)).all()
        return [{"id": t.id, "title": t.title, "lat": t.lat, "lng": t.lng, "country": t.country, "city": t.city, "cover_image": t.cover_image} for t in trips]

@app.get("/map/community")
def map_community(user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        trips = s.exec(select(Trip).where(Trip.is_public == True, Trip.lat != None)).all()
        uid = user.id if user else None
        return [{"id": t.id, "title": t.title, "lat": t.lat, "lng": t.lng, "country": t.country, "city": t.city,
                 "author": _get_author_mini(t.user_id, s), "cover_image": t.cover_image} for t in trips]

def _get_author_mini(user_id: int, s: Session) -> dict:
    u = s.get(User, user_id)
    return {"username": u.username, "avatar_url": u.avatar_url} if u else {}

# ─── Google Places suggestions ────────────────────────────────────────────────

@app.get("/suggestions/nearby")
async def suggestions_nearby(lat: float, lng: float, type: str = "restaurant", radius: int = 5000):
    if not GOOGLE_PLACES_API_KEY:
        return _mock_suggestions(lat, lng, type)
    url = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
    params = {
        "location": f"{lat},{lng}",
        "radius": radius,
        "type": type,
        "key": GOOGLE_PLACES_API_KEY,
        "language": "fr",
        "rankby": "prominence",
    }
    async with httpx.AsyncClient() as client:
        resp = await client.get(url, params=params)
    data = resp.json()
    results = data.get("results", [])[:12]
    return [
        {
            "place_id": r.get("place_id"),
            "name": r.get("name"),
            "rating": r.get("rating"),
            "user_ratings_total": r.get("user_ratings_total"),
            "vicinity": r.get("vicinity"),
            "lat": r["geometry"]["location"]["lat"],
            "lng": r["geometry"]["location"]["lng"],
            "types": r.get("types", []),
            "photo_ref": r["photos"][0]["photo_reference"] if r.get("photos") else None,
            "open_now": r.get("opening_hours", {}).get("open_now"),
        }
        for r in results
        if "geometry" in r
    ]

@app.get("/suggestions/destination")
async def suggestions_destination(country: Optional[str] = None, interests: Optional[str] = None):
    if not GOOGLE_PLACES_API_KEY:
        return _mock_destinations()
    query = f"top tourist destination {country or 'world'}"
    if interests:
        query += f" {interests}"
    url = "https://maps.googleapis.com/maps/api/place/textsearch/json"
    params = {"query": query, "key": GOOGLE_PLACES_API_KEY, "language": "fr"}
    async with httpx.AsyncClient() as client:
        resp = await client.get(url, params=params)
    data = resp.json()
    results = data.get("results", [])[:8]
    return [
        {
            "place_id": r.get("place_id"),
            "name": r.get("name"),
            "rating": r.get("rating"),
            "formatted_address": r.get("formatted_address"),
            "lat": r["geometry"]["location"]["lat"],
            "lng": r["geometry"]["location"]["lng"],
            "types": r.get("types", []),
        }
        for r in results
        if "geometry" in r
    ]

def _mock_suggestions(lat: float, lng: float, type: str) -> list:
    labels = {
        "restaurant": ["Le Café des Voyageurs", "Chez Marie", "The Local Kitchen", "Spice Garden"],
        "hotel": ["Grand Hotel du Monde", "Auberge du Soleil", "City Boutique Hotel"],
        "tourist_attraction": ["Place Centrale", "Musée d'Histoire", "Vieux Quartier"],
    }
    names = labels.get(type, labels["restaurant"])
    return [
        {"place_id": f"mock_{i}", "name": name, "rating": round(3.5 + i * 0.3, 1),
         "user_ratings_total": 120 + i * 50, "vicinity": "Centre-ville",
         "lat": lat + (i - 2) * 0.002, "lng": lng + (i - 2) * 0.003,
         "types": [type], "photo_ref": None, "open_now": True}
        for i, name in enumerate(names)
    ]

def _mock_destinations() -> list:
    return [
        {"name": "Paris, France", "lat": 48.8566, "lng": 2.3522, "rating": 4.7, "formatted_address": "Paris, France"},
        {"name": "Tokyo, Japon", "lat": 35.6762, "lng": 139.6503, "rating": 4.8, "formatted_address": "Tokyo, Japon"},
        {"name": "New York, USA", "lat": 40.7128, "lng": -74.0060, "rating": 4.6, "formatted_address": "New York, USA"},
        {"name": "Rome, Italie", "lat": 41.9028, "lng": 12.4964, "rating": 4.7, "formatted_address": "Rome, Italie"},
        {"name": "Barcelone, Espagne", "lat": 41.3851, "lng": 2.1734, "rating": 4.6, "formatted_address": "Barcelone, Espagne"},
        {"name": "Marrakech, Maroc", "lat": 31.6295, "lng": -7.9811, "rating": 4.5, "formatted_address": "Marrakech, Maroc"},
        {"name": "Istanbul, Turquie", "lat": 41.0082, "lng": 28.9784, "rating": 4.6, "formatted_address": "Istanbul, Turquie"},
        {"name": "Bali, Indonésie", "lat": -8.4095, "lng": 115.1889, "rating": 4.8, "formatted_address": "Bali, Indonésie"},
    ]

# ─── Photo upload helper ───────────────────────────────────────────────────────

@app.post("/upload/photo")
async def upload_photo(file: UploadFile = File(...), user: User = Depends(require_user)):
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image trop grande (max 10 Mo)")
    b64 = base64.b64encode(data).decode()
    mime = file.content_type or "image/jpeg"
    return {"url": f"data:{mime};base64,{b64}"}

# ─── Stats ────────────────────────────────────────────────────────────────────

@app.get("/stats/global")
def global_stats():
    with Session(engine) as s:
        users = len(s.exec(select(User)).all())
        trips = len(s.exec(select(Trip).where(Trip.is_public == True)).all())
        countries = len(set(t.country for t in s.exec(select(Trip)).all() if t.country))
        return {"users": users, "trips": trips, "countries_covered": countries}


# ─── Trending countries (UNWTO ranking + app trips) ───────────────────────────

UNWTO_RANKING = [
    {"rank": 1,  "name": "France",        "flag": "🇫🇷", "visitors_m": 100.0, "region": "Europe",        "highlights": ["Paris", "Côte d'Azur", "Alpes", "Bordeaux"],      "lat": 46.2276,  "lng": 2.2137},
    {"rank": 2,  "name": "Espagne",       "flag": "🇪🇸", "visitors_m": 85.1,  "region": "Europe",        "highlights": ["Barcelone", "Madrid", "Ibiza", "Séville"],         "lat": 40.4168,  "lng": -3.7038},
    {"rank": 3,  "name": "USA",           "flag": "🇺🇸", "visitors_m": 79.3,  "region": "Amériques",     "highlights": ["New York", "Miami", "Los Angeles", "Las Vegas"],   "lat": 37.0902,  "lng": -95.7129},
    {"rank": 4,  "name": "Turquie",       "flag": "🇹🇷", "visitors_m": 55.9,  "region": "Europe/Asie",   "highlights": ["Istanbul", "Cappadoce", "Antalya", "Pamukkale"],   "lat": 38.9637,  "lng": 35.2433},
    {"rank": 5,  "name": "Italie",        "flag": "🇮🇹", "visitors_m": 54.7,  "region": "Europe",        "highlights": ["Rome", "Venise", "Florence", "Amalfi"],            "lat": 41.8719,  "lng": 12.5674},
    {"rank": 6,  "name": "Mexique",       "flag": "🇲🇽", "visitors_m": 42.1,  "region": "Amériques",     "highlights": ["Cancún", "Mexico", "Tulum", "Oaxaca"],             "lat": 23.6345,  "lng": -102.5528},
    {"rank": 7,  "name": "Royaume-Uni",   "flag": "🇬🇧", "visitors_m": 38.9,  "region": "Europe",        "highlights": ["Londres", "Édimbourg", "Liverpool", "Oxford"],     "lat": 55.3781,  "lng": -3.4360},
    {"rank": 8,  "name": "Allemagne",     "flag": "🇩🇪", "visitors_m": 35.6,  "region": "Europe",        "highlights": ["Berlin", "Munich", "Hambourg", "Cologne"],         "lat": 51.1657,  "lng": 10.4515},
    {"rank": 9,  "name": "Grèce",         "flag": "🇬🇷", "visitors_m": 33.0,  "region": "Europe",        "highlights": ["Santorin", "Mykonos", "Athènes", "Crète"],         "lat": 39.0742,  "lng": 21.8243},
    {"rank": 10, "name": "Portugal",      "flag": "🇵🇹", "visitors_m": 27.0,  "region": "Europe",        "highlights": ["Lisbonne", "Porto", "Algarve", "Madère"],          "lat": 39.3999,  "lng": -8.2245},
    {"rank": 11, "name": "Japon",         "flag": "🇯🇵", "visitors_m": 25.1,  "region": "Asie",          "highlights": ["Tokyo", "Kyoto", "Osaka", "Hokkaido"],             "lat": 36.2048,  "lng": 138.2529},
    {"rank": 12, "name": "Thaïlande",     "flag": "🇹🇭", "visitors_m": 22.0,  "region": "Asie",          "highlights": ["Bangkok", "Phuket", "Chiang Mai", "Koh Samui"],   "lat": 15.8700,  "lng": 100.9925},
    {"rank": 13, "name": "Maroc",         "flag": "🇲🇦", "visitors_m": 17.4,  "region": "Afrique",       "highlights": ["Marrakech", "Fès", "Essaouira", "Chefchaouen"],   "lat": 31.7917,  "lng": -7.0926},
    {"rank": 14, "name": "Indonésie",     "flag": "🇮🇩", "visitors_m": 16.1,  "region": "Asie",          "highlights": ["Bali", "Jakarta", "Lombok", "Yogyakarta"],         "lat": -0.7893,  "lng": 113.9213},
    {"rank": 15, "name": "Émirats Arabes","flag": "🇦🇪", "visitors_m": 14.4,  "region": "Moyen-Orient",  "highlights": ["Dubaï", "Abu Dhabi", "Sharjah"],                  "lat": 23.4241,  "lng": 53.8478},
    {"rank": 16, "name": "Inde",          "flag": "🇮🇳", "visitors_m": 14.0,  "region": "Asie",          "highlights": ["Rajasthan", "Goa", "Agra", "Kerala"],             "lat": 20.5937,  "lng": 78.9629},
    {"rank": 17, "name": "Chine",         "flag": "🇨🇳", "visitors_m": 13.7,  "region": "Asie",          "highlights": ["Shanghai", "Pékin", "Xi'an", "Guilin"],            "lat": 35.8617,  "lng": 104.1954},
    {"rank": 18, "name": "Autriche",      "flag": "🇦🇹", "visitors_m": 13.6,  "region": "Europe",        "highlights": ["Vienne", "Salzbourg", "Innsbruck", "Hallstatt"],  "lat": 47.5162,  "lng": 14.5501},
    {"rank": 19, "name": "Brésil",        "flag": "🇧🇷", "visitors_m": 12.0,  "region": "Amériques",     "highlights": ["Rio de Janeiro", "São Paulo", "Amazon", "Salvador"], "lat": -14.2350, "lng": -51.9253},
    {"rank": 20, "name": "Algérie",       "flag": "🇩🇿", "visitors_m": 3.5,   "region": "Afrique",       "highlights": ["Alger", "Tlemcen", "Ghardaïa", "Tamanrasset"],   "lat": 28.0339,  "lng": 1.6596},
]

@app.get("/trending/countries")
def trending_countries():
    with Session(engine) as s:
        all_trips = s.exec(select(Trip).where(Trip.is_public == True)).all()
        # count trips per country name
        trip_counts: dict[str, int] = {}
        for t in all_trips:
            if t.country:
                trip_counts[t.country] = trip_counts.get(t.country, 0) + 1

    result = []
    for c in UNWTO_RANKING:
        app_trips = trip_counts.get(c["name"], 0)
        # trending score: 70% UNWTO weight + 30% app trips normalised
        score = c["visitors_m"] + app_trips * 2
        result.append({**c, "app_trips": app_trips, "trending_score": round(score, 1)})

    result.sort(key=lambda x: x["trending_score"], reverse=True)
    return result


# ─── Pro / Business space ──────────────────────────────────────────────────────
# Abonnement mensuel 19 $/mois par prestataire. 0 % de commission sur les réservations.
# Le voyageur paie le prix affiché. Le pro reçoit 100 % du montant.

class BusinessCreate(SQLModel):
    name: str
    type: str
    description: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    logo: Optional[str] = None

class OfferCreate(SQLModel):
    title: str
    description: Optional[str] = None
    category: str
    price: float
    currency: str = "EUR"
    duration: Optional[str] = None
    max_people: int = 10
    available: bool = True
    cover_image: Optional[str] = None
    destination: Optional[str] = None
    includes: Optional[str] = None

class BookingCreate(SQLModel):
    people_count: int = 1
    message: Optional[str] = None
    travel_date: Optional[str] = None

class ReviewCreate(SQLModel):
    rating: float
    text: Optional[str] = None


def _biz_dict(b: Business, s: Session) -> dict:
    owner = s.get(User, b.user_id)
    offers_count = len(s.exec(select(ProOffer).where(ProOffer.business_id == b.id)).all())
    return {
        "id": b.id, "user_id": b.user_id, "name": b.name, "type": b.type,
        "description": b.description, "address": b.address, "city": b.city,
        "country": b.country, "lat": b.lat, "lng": b.lng, "phone": b.phone,
        "website": b.website, "logo": b.logo, "verified": b.verified,
        "subscription_active": b.subscription_active,
        "subscription_until": b.subscription_until,
        "total_revenue": b.total_revenue,
        "created_at": b.created_at, "offers_count": offers_count,
        "owner": {"username": owner.username, "full_name": owner.full_name} if owner else None,
    }

def _offer_dict(o: ProOffer, s: Session) -> dict:
    biz = s.get(Business, o.business_id)
    return {
        "id": o.id, "business_id": o.business_id, "title": o.title,
        "description": o.description, "category": o.category, "price": o.price,
        "currency": o.currency, "duration": o.duration, "max_people": o.max_people,
        "available": o.available, "cover_image": o.cover_image,
        "destination": o.destination, "includes": o.includes,
        "bookings_count": o.bookings_count, "rating_avg": o.rating_avg,
        "created_at": o.created_at,
        "business": {"id": biz.id, "name": biz.name, "logo": biz.logo, "city": biz.city, "country": biz.country, "verified": biz.verified} if biz else None,
    }

def _booking_dict(bk: Booking, s: Session) -> dict:
    offer = s.get(ProOffer, bk.offer_id)
    traveler = s.get(User, bk.user_id)
    return {
        "id": bk.id, "offer_id": bk.offer_id, "business_id": bk.business_id,
        "people_count": bk.people_count, "unit_price": bk.unit_price,
        "total_price": bk.total_price, "status": bk.status,
        "message": bk.message, "travel_date": bk.travel_date,
        "created_at": bk.created_at, "review_rating": bk.review_rating,
        "review_text": bk.review_text,
        "offer": {"title": offer.title, "cover_image": offer.cover_image, "category": offer.category} if offer else None,
        "traveler": {"username": traveler.username, "full_name": traveler.full_name, "avatar_url": traveler.avatar_url} if traveler else None,
    }


# Business CRUD

@app.post("/pro/businesses")
def register_business(req: BusinessCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        existing = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if existing:
            raise HTTPException(status_code=400, detail="Vous avez déjà un espace pro")
        b = Business(user_id=user.id, **req.model_dump())
        s.add(b)
        s.commit()
        s.refresh(b)
        return _biz_dict(b, s)

@app.get("/pro/businesses")
def list_businesses(type: Optional[str] = None, country: Optional[str] = None, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        q = select(Business)
        if type:
            q = q.where(Business.type == type)
        if country:
            q = q.where(Business.country == country)
        bizs = s.exec(q.order_by(Business.created_at.desc())).all()
        return [_biz_dict(b, s) for b in bizs]

@app.get("/pro/businesses/me")
def my_business(user: User = Depends(require_user)):
    with Session(engine) as s:
        b = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not b:
            raise HTTPException(status_code=404, detail="Aucun espace pro")
        return _biz_dict(b, s)

@app.get("/pro/businesses/{biz_id}")
def get_business(biz_id: int, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        b = s.get(Business, biz_id)
        if not b:
            raise HTTPException(status_code=404, detail="Espace pro introuvable")
        return _biz_dict(b, s)

@app.put("/pro/businesses/{biz_id}")
def update_business(biz_id: int, req: BusinessCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        b = s.get(Business, biz_id)
        if not b or b.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        for k, v in req.model_dump().items():
            setattr(b, k, v)
        s.add(b)
        s.commit()
        s.refresh(b)
        return _biz_dict(b, s)


# Offers

@app.post("/pro/offers")
def create_offer(req: OfferCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        b = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not b:
            raise HTTPException(status_code=404, detail="Espace pro requis")
        o = ProOffer(business_id=b.id, **req.model_dump())
        s.add(o)
        s.commit()
        s.refresh(o)
        return _offer_dict(o, s)

@app.get("/pro/offers")
def list_offers(business_id: Optional[int] = None, category: Optional[str] = None, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        q = select(ProOffer).where(ProOffer.available == True)
        if business_id:
            q = q.where(ProOffer.business_id == business_id)
        if category:
            q = q.where(ProOffer.category == category)
        offers = s.exec(q.order_by(ProOffer.created_at.desc())).all()
        return [_offer_dict(o, s) for o in offers]

@app.get("/pro/offers/mine")
def my_offers(user: User = Depends(require_user)):
    with Session(engine) as s:
        b = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not b:
            return []
        offers = s.exec(select(ProOffer).where(ProOffer.business_id == b.id).order_by(ProOffer.created_at.desc())).all()
        return [_offer_dict(o, s) for o in offers]

@app.get("/pro/offers/{offer_id}")
def get_offer(offer_id: int, user: Optional[User] = Depends(current_user)):
    with Session(engine) as s:
        o = s.get(ProOffer, offer_id)
        if not o:
            raise HTTPException(status_code=404, detail="Offre introuvable")
        return _offer_dict(o, s)

@app.put("/pro/offers/{offer_id}")
def update_offer(offer_id: int, req: OfferCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        o = s.get(ProOffer, offer_id)
        biz = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not o or not biz or o.business_id != biz.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        for k, v in req.model_dump().items():
            setattr(o, k, v)
        s.add(o)
        s.commit()
        s.refresh(o)
        return _offer_dict(o, s)

@app.delete("/pro/offers/{offer_id}")
def delete_offer(offer_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        o = s.get(ProOffer, offer_id)
        biz = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not o or not biz or o.business_id != biz.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        s.delete(o)
        s.commit()
        return {"ok": True}


# Bookings

@app.post("/pro/offers/{offer_id}/book")
def book_offer(offer_id: int, req: BookingCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        o = s.get(ProOffer, offer_id)
        if not o or not o.available:
            raise HTTPException(status_code=404, detail="Offre indisponible")
        biz = s.get(Business, o.business_id)
        if biz and biz.user_id == user.id:
            raise HTTPException(status_code=400, detail="Vous ne pouvez pas réserver votre propre offre")
        total = round(o.price * req.people_count, 2)
        bk = Booking(
            offer_id=offer_id,
            business_id=o.business_id,
            user_id=user.id,
            people_count=req.people_count,
            unit_price=o.price,
            total_price=total,   # 100% reversé au pro (0% commission)
            message=req.message,
            travel_date=req.travel_date,
        )
        s.add(bk)
        o.bookings_count = (o.bookings_count or 0) + 1
        s.add(o)
        # notifier le pro d'une nouvelle demande
        if biz:
            _notify(s, biz.user_id, user.id, "booking_request",
                    f"Nouvelle réservation de {user.username} pour « {o.title} »", booking_id=None)
        s.commit()
        s.refresh(bk)
        return _booking_dict(bk, s)

@app.get("/pro/bookings/mine")
def my_bookings_as_traveler(user: User = Depends(require_user)):
    with Session(engine) as s:
        bookings = s.exec(select(Booking).where(Booking.user_id == user.id).order_by(Booking.created_at.desc())).all()
        return [_booking_dict(bk, s) for bk in bookings]

@app.get("/pro/bookings/business")
def my_bookings_as_pro(user: User = Depends(require_user)):
    with Session(engine) as s:
        biz = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not biz:
            return []
        bookings = s.exec(select(Booking).where(Booking.business_id == biz.id).order_by(Booking.created_at.desc())).all()
        return [_booking_dict(bk, s) for bk in bookings]

@app.put("/pro/bookings/{booking_id}/status")
def update_booking_status(booking_id: int, status: str, user: User = Depends(require_user)):
    with Session(engine) as s:
        bk = s.get(Booking, booking_id)
        if not bk:
            raise HTTPException(status_code=404, detail="Réservation introuvable")
        biz = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not biz or bk.business_id != biz.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        if status not in ("confirmed", "cancelled", "completed"):
            raise HTTPException(status_code=400, detail="Statut invalide")
        old_status = bk.status
        bk.status = status
        # When booking is completed → update business revenue counters
        if status == "completed" and old_status != "completed":
            biz.total_revenue = round((biz.total_revenue or 0) + bk.total_price, 2)
            s.add(biz)
        # notifier le voyageur du changement de statut
        label = {"confirmed": "confirmée ✅", "cancelled": "annulée ✕", "completed": "terminée 🏁"}.get(status, status)
        offer_obj = s.get(ProOffer, bk.offer_id)
        offer_title = offer_obj.title if offer_obj else f"offre #{bk.offer_id}"
        _notify(s, bk.user_id, biz.user_id if biz else None, f"booking_{status}",
                f"Ta réservation « {offer_title} » a été {label}")
        s.add(bk)
        s.commit()
        s.refresh(bk)
        return _booking_dict(bk, s)

@app.post("/pro/bookings/{booking_id}/review")
def review_booking(booking_id: int, req: ReviewCreate, user: User = Depends(require_user)):
    with Session(engine) as s:
        bk = s.get(Booking, booking_id)
        if not bk or bk.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        if bk.status != "completed":
            raise HTTPException(status_code=400, detail="Réservation non terminée")
        bk.review_rating = req.rating
        bk.review_text = req.text
        s.add(bk)
        # recompute offer average rating
        o = s.get(ProOffer, bk.offer_id)
        if o:
            rated = s.exec(select(Booking).where(Booking.offer_id == o.id, Booking.review_rating != None)).all()
            o.rating_avg = round(sum(r.review_rating for r in rated) / len(rated), 1) if rated else None
            s.add(o)
        s.commit()
        return {"ok": True}

@app.get("/pro/stats")
def pro_stats(user: User = Depends(require_user)):
    with Session(engine) as s:
        biz = s.exec(select(Business).where(Business.user_id == user.id)).first()
        if not biz:
            raise HTTPException(status_code=404, detail="Espace pro requis")
        bookings = s.exec(select(Booking).where(Booking.business_id == biz.id)).all()
        pending = sum(1 for b in bookings if b.status == "pending")
        confirmed = sum(1 for b in bookings if b.status == "confirmed")
        completed = sum(1 for b in bookings if b.status == "completed")
        total_rev = sum(b.total_price for b in bookings if b.status == "completed")
        return {
            "business": _biz_dict(biz, s),
            "bookings_total": len(bookings),
            "bookings_pending": pending,
            "bookings_confirmed": confirmed,
            "bookings_completed": completed,
            "total_revenue": round(total_rev, 2),  # 100% reversé au pro
            "subscription_price": SUBSCRIPTION_PRICE,
            "subscription_active": biz.subscription_active,
            "subscription_until": biz.subscription_until,
        }


# ─── Recherche globale ─────────────────────────────────────────────────────────

@app.get("/search")
def search(q: str = "", user: Optional[User] = Depends(current_user)):
    if not q.strip():
        return {"trips": [], "users": [], "businesses": []}
    q_low = q.lower()
    with Session(engine) as s:
        uid = user.id if user else None

        # Trips
        all_trips = s.exec(select(Trip).where(Trip.is_public == True)).all()
        trips = [t for t in all_trips if q_low in (t.title or "").lower()
                 or q_low in (t.country or "").lower()
                 or q_low in (t.city or "").lower()
                 or q_low in (t.description or "").lower()][:20]

        # Users
        all_users = s.exec(select(User)).all()
        users = [u for u in all_users if q_low in (u.username or "").lower()
                 or q_low in (u.full_name or "").lower()][:10]

        # Businesses
        all_biz = s.exec(select(Business)).all()
        bizs = [b for b in all_biz if q_low in (b.name or "").lower()
                or q_low in (b.city or "").lower()
                or q_low in (b.country or "").lower()
                or q_low in (b.type or "").lower()
                or q_low in (b.description or "").lower()][:10]

        return {
            "trips": [_trip_dict(t, s, uid) for t in trips],
            "users": [{"id": u.id, "username": u.username, "full_name": u.full_name,
                       "avatar_url": u.avatar_url, "countries_visited": u.countries_visited} for u in users],
            "businesses": [_biz_dict(b, s) for b in bizs],
        }


# ─── Stats personnelles ────────────────────────────────────────────────────────

@app.get("/stats/me")
def my_stats(user: User = Depends(require_user)):
    with Session(engine) as s:
        trips = s.exec(select(Trip).where(Trip.user_id == user.id)).all()
        exps = s.exec(select(Experience).where(Experience.user_id == user.id)).all()
        likes_received = sum(t.likes_count or 0 for t in trips if t.is_public)
        countries = list(set(t.country for t in trips if t.country))
        followers = len(s.exec(select(Follow).where(Follow.following_id == user.id)).all())
        following = len(s.exec(select(Follow).where(Follow.follower_id == user.id)).all())

        # catégories d'expériences
        cat_counts: dict[str, int] = {}
        for e in exps:
            cat = e.category or "autre"
            cat_counts[cat] = cat_counts.get(cat, 0) + 1

        # pays par région approximative
        trip_by_country: dict[str, int] = {}
        for t in trips:
            if t.country:
                trip_by_country[t.country] = trip_by_country.get(t.country, 0) + 1

        return {
            "trips_total": len(trips),
            "trips_public": sum(1 for t in trips if t.is_public),
            "experiences_total": len(exps),
            "countries_visited": countries,
            "countries_count": len(countries),
            "likes_received": likes_received,
            "followers": followers,
            "following": following,
            "exp_by_category": cat_counts,
            "trips_by_country": trip_by_country,
            "member_since": user.created_at,
        }


# ─── Notifications ─────────────────────────────────────────────────────────────

@app.get("/notifications")
def get_notifications(user: User = Depends(require_user)):
    with Session(engine) as s:
        notifs = s.exec(
            select(Notification).where(Notification.user_id == user.id)
            .order_by(Notification.created_at.desc()).limit(50)
        ).all()
        result = []
        for n in notifs:
            actor = s.get(User, n.actor_id) if n.actor_id else None
            result.append({
                "id": n.id,
                "type": n.type,
                "message": n.message,
                "read": n.read,
                "created_at": n.created_at,
                "trip_id": n.trip_id,
                "experience_id": n.experience_id,
                "booking_id": n.booking_id,
                "actor": {"username": actor.username, "avatar_url": actor.avatar_url} if actor else None,
            })
        return result

@app.get("/notifications/unread-count")
def unread_count(user: User = Depends(require_user)):
    with Session(engine) as s:
        count = len(s.exec(select(Notification).where(
            Notification.user_id == user.id, Notification.read == False
        )).all())
        return {"count": count}

@app.post("/notifications/read-all")
def mark_all_read(user: User = Depends(require_user)):
    with Session(engine) as s:
        notifs = s.exec(select(Notification).where(
            Notification.user_id == user.id, Notification.read == False
        )).all()
        for n in notifs:
            n.read = True
            s.add(n)
        s.commit()
        return {"ok": True}

@app.put("/notifications/{notif_id}/read")
def mark_read(notif_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        n = s.get(Notification, notif_id)
        if not n or n.user_id != user.id:
            raise HTTPException(status_code=403, detail="Non autorisé")
        n.read = True
        s.add(n)
        s.commit()
        return {"ok": True}

# ─── Bookmarks ────────────────────────────────────────────────────────────────

@app.post("/bookmarks/{trip_id}")
def toggle_bookmark(trip_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        trip = s.get(Trip, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Voyage introuvable")
        existing = s.exec(select(Bookmark).where(Bookmark.user_id == user.id, Bookmark.trip_id == trip_id)).first()
        if existing:
            s.delete(existing)
            s.commit()
            return {"bookmarked": False}
        bm = Bookmark(user_id=user.id, trip_id=trip_id)
        s.add(bm)
        s.commit()
        return {"bookmarked": True}

@app.get("/bookmarks")
def get_bookmarks(user: User = Depends(require_user)):
    with Session(engine) as s:
        bms = s.exec(select(Bookmark).where(Bookmark.user_id == user.id).order_by(Bookmark.created_at.desc())).all()
        trips = []
        for bm in bms:
            t = s.get(Trip, bm.trip_id)
            if t and t.is_public:
                trips.append(_trip_dict(t, s, user.id))
        return trips

# ─── Messages ─────────────────────────────────────────────────────────────────

def _msg_dict(m: Message, s: Session) -> dict:
    sender = s.get(User, m.sender_id)
    return {
        "id": m.id, "content": m.content, "read": m.read, "created_at": m.created_at,
        "sender": {"id": sender.id, "username": sender.username, "full_name": sender.full_name, "avatar_url": sender.avatar_url} if sender else None,
        "sender_id": m.sender_id, "receiver_id": m.receiver_id,
    }

@app.get("/messages/conversations")
def list_conversations(user: User = Depends(require_user)):
    with Session(engine) as s:
        sent = s.exec(select(Message).where(Message.sender_id == user.id)).all()
        received = s.exec(select(Message).where(Message.receiver_id == user.id)).all()
        partner_ids: set[int] = set()
        for m in sent: partner_ids.add(m.receiver_id)
        for m in received: partner_ids.add(m.sender_id)
        convs = []
        for pid in partner_ids:
            partner = s.get(User, pid)
            if not partner: continue
            msgs = s.exec(select(Message).where(
                ((Message.sender_id == user.id) & (Message.receiver_id == pid)) |
                ((Message.sender_id == pid) & (Message.receiver_id == user.id))
            ).order_by(Message.created_at.desc()).limit(1)).all()
            last = msgs[0] if msgs else None
            unread = len(s.exec(select(Message).where(
                Message.sender_id == pid, Message.receiver_id == user.id, Message.read == False
            )).all())
            convs.append({
                "partner": {"id": partner.id, "username": partner.username, "full_name": partner.full_name, "avatar_url": partner.avatar_url},
                "last_message": _msg_dict(last, s) if last else None,
                "unread_count": unread,
            })
        convs.sort(key=lambda c: c["last_message"]["created_at"] if c["last_message"] else "", reverse=True)
        return convs

@app.get("/messages/{username}")
def get_conversation(username: str, user: User = Depends(require_user)):
    with Session(engine) as s:
        partner = s.exec(select(User).where(User.username == username)).first()
        if not partner: raise HTTPException(404, "Utilisateur introuvable")
        msgs = s.exec(select(Message).where(
            ((Message.sender_id == user.id) & (Message.receiver_id == partner.id)) |
            ((Message.sender_id == partner.id) & (Message.receiver_id == user.id))
        ).order_by(Message.created_at.asc())).all()
        # mark as read
        for m in msgs:
            if m.receiver_id == user.id and not m.read:
                m.read = True; s.add(m)
        s.commit()
        return [_msg_dict(m, s) for m in msgs]

@app.post("/messages/{username}")
def send_message(username: str, body: dict, user: User = Depends(require_user)):
    content = (body.get("content") or "").strip()
    if not content: raise HTTPException(400, "Message vide")
    with Session(engine) as s:
        partner = s.exec(select(User).where(User.username == username)).first()
        if not partner: raise HTTPException(404, "Utilisateur introuvable")
        m = Message(sender_id=user.id, receiver_id=partner.id, content=content)
        s.add(m); s.commit(); s.refresh(m)
        return _msg_dict(m, s)

@app.get("/messages/unread/count")
def messages_unread(user: User = Depends(require_user)):
    with Session(engine) as s:
        count = len(s.exec(select(Message).where(Message.receiver_id == user.id, Message.read == False)).all())
        return {"count": count}

# ─── Budget / Dépenses ────────────────────────────────────────────────────────

@app.get("/trips/{trip_id}/expenses")
def list_expenses(trip_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        trip = s.get(Trip, trip_id)
        if not trip: raise HTTPException(404)
        if trip.user_id != user.id: raise HTTPException(403)
        exps = s.exec(select(Expense).where(Expense.trip_id == trip_id).order_by(Expense.created_at.desc())).all()
        return [{"id": e.id, "amount": e.amount, "currency": e.currency, "category": e.category, "description": e.description, "expense_date": e.expense_date, "created_at": e.created_at} for e in exps]

@app.post("/trips/{trip_id}/expenses")
def add_expense(trip_id: int, body: dict, user: User = Depends(require_user)):
    with Session(engine) as s:
        trip = s.get(Trip, trip_id)
        if not trip or trip.user_id != user.id: raise HTTPException(403)
        e = Expense(trip_id=trip_id, user_id=user.id,
                    amount=float(body.get("amount", 0)),
                    currency=body.get("currency", "EUR"),
                    category=body.get("category", "autre"),
                    description=body.get("description"),
                    expense_date=body.get("expense_date"))
        s.add(e); s.commit(); s.refresh(e)
        return {"id": e.id, "amount": e.amount, "currency": e.currency, "category": e.category, "description": e.description, "expense_date": e.expense_date, "created_at": e.created_at}

@app.delete("/expenses/{expense_id}")
def delete_expense(expense_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        e = s.get(Expense, expense_id)
        if not e or e.user_id != user.id: raise HTTPException(403)
        s.delete(e); s.commit()
        return {"ok": True}

# ─── Checklist ────────────────────────────────────────────────────────────────

@app.get("/trips/{trip_id}/checklist")
def get_checklist(trip_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        items = s.exec(select(ChecklistItem).where(ChecklistItem.trip_id == trip_id, ChecklistItem.user_id == user.id).order_by(ChecklistItem.created_at.asc())).all()
        return [{"id": i.id, "text": i.text, "checked": i.checked, "category": i.category} for i in items]

@app.post("/trips/{trip_id}/checklist")
def add_checklist_item(trip_id: int, body: dict, user: User = Depends(require_user)):
    with Session(engine) as s:
        trip = s.get(Trip, trip_id)
        if not trip or trip.user_id != user.id: raise HTTPException(403)
        item = ChecklistItem(trip_id=trip_id, user_id=user.id,
                             text=body.get("text", ""),
                             category=body.get("category", "général"))
        s.add(item); s.commit(); s.refresh(item)
        return {"id": item.id, "text": item.text, "checked": item.checked, "category": item.category}

@app.put("/checklist/{item_id}")
def update_checklist_item(item_id: int, body: dict, user: User = Depends(require_user)):
    with Session(engine) as s:
        item = s.get(ChecklistItem, item_id)
        if not item or item.user_id != user.id: raise HTTPException(403)
        if "checked" in body: item.checked = body["checked"]
        if "text" in body: item.text = body["text"]
        s.add(item); s.commit()
        return {"id": item.id, "text": item.text, "checked": item.checked, "category": item.category}

@app.delete("/checklist/{item_id}")
def delete_checklist_item(item_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        item = s.get(ChecklistItem, item_id)
        if not item or item.user_id != user.id: raise HTTPException(403)
        s.delete(item); s.commit()
        return {"ok": True}

# ─── Stories ──────────────────────────────────────────────────────────────────

def _story_dict(st: Story, s: Session) -> dict:
    author = s.get(User, st.user_id)
    return {
        "id": st.id, "content": st.content, "photo_url": st.photo_url,
        "country": st.country, "city": st.city,
        "expires_at": st.expires_at, "views_count": st.views_count, "created_at": st.created_at,
        "author": {"id": author.id, "username": author.username, "full_name": author.full_name, "avatar_url": author.avatar_url} if author else None,
    }

@app.get("/stories")
def get_stories(user: Optional[User] = Depends(current_user)):
    now = datetime.utcnow().isoformat()
    with Session(engine) as s:
        stories = s.exec(select(Story).where(Story.expires_at > now).order_by(Story.created_at.desc())).all()
        return [_story_dict(st, s) for st in stories]

@app.post("/stories")
def create_story(body: dict, user: User = Depends(require_user)):
    expires = (datetime.utcnow() + timedelta(hours=24)).isoformat()
    with Session(engine) as s:
        st = Story(user_id=user.id, content=body.get("content"), photo_url=body.get("photo_url"),
                   country=body.get("country"), city=body.get("city"), expires_at=expires)
        s.add(st); s.commit(); s.refresh(st)
        return _story_dict(st, s)

@app.post("/stories/{story_id}/view")
def view_story(story_id: int):
    with Session(engine) as s:
        st = s.get(Story, story_id)
        if st: st.views_count += 1; s.add(st); s.commit()
        return {"ok": True}

@app.delete("/stories/{story_id}")
def delete_story(story_id: int, user: User = Depends(require_user)):
    with Session(engine) as s:
        st = s.get(Story, story_id)
        if not st or st.user_id != user.id: raise HTTPException(403)
        s.delete(st); s.commit()
        return {"ok": True}


# ─── Leaderboard ──────────────────────────────────────────────────────────────

@app.get("/leaderboard")
def get_leaderboard():
    with Session(engine) as s:
        users = s.exec(select(User)).all()
        results = []
        for u in users:
            trips = s.exec(select(Trip).where(Trip.user_id == u.id, Trip.is_public == True)).all()
            countries = list(set(t.country for t in trips if t.country))
            likes = sum(t.likes_count or 0 for t in trips)
            followers_count = len(s.exec(select(Follow).where(Follow.following_id == u.id)).all())
            score = len(countries) * 10 + len(trips) * 2 + likes + followers_count * 5
            results.append({
                "username": u.username,
                "full_name": u.full_name or u.username,
                "avatar_url": u.avatar_url,
                "countries_count": len(countries),
                "trips_count": len(trips),
                "likes_received": likes,
                "followers": followers_count,
                "score": score,
            })
        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:20]


# ─── Recommandations ──────────────────────────────────────────────────────────

COUNTRY_REGIONS: dict[str, list[str]] = {
    "europe": ["France", "Italie", "Espagne", "Portugal", "Grèce", "Allemagne", "Autriche", "Suisse", "Pays-Bas", "Pologne", "Serbie", "Islande", "Royaume-Uni"],
    "asie": ["Japon", "Thaïlande", "Vietnam", "Cambodge", "Malaisie", "Indonésie", "Philippines", "Singapour", "Inde", "Chine", "Corée du Sud", "Népal", "Azerbaïdjan"],
    "maghreb_moyen_orient": ["Maroc", "Algérie", "Tunisie", "Égypte", "Jordanie", "Liban", "Arabie Saoudite", "Émirats Arabes Unis", "Qatar", "Koweït", "Turquie", "Yémen"],
    "ameriques": ["USA", "Mexique", "Cuba", "Colombie", "Brésil", "Argentine", "Venezuela"],
    "afrique": ["Afrique du Sud"],
    "oceanie": ["Australie"],
}

COUNTRY_REASONS: dict[str, str] = {
    "Japon": "Culture unique, gastronomie exceptionnelle",
    "Thaïlande": "Temples, plages paradisiaques, street food",
    "Italie": "Histoire, art et cuisine méditerranéenne",
    "Maroc": "Médinas colorées, désert du Sahara",
    "Portugal": "Doux, authentique, bord de mer",
    "Grèce": "Îles de rêve, antiquités, soleil",
    "Islande": "Aurores boréales, nature sauvage",
    "Vietnam": "Baie d'Along, lanterne de Hoi An, pho",
    "Colombie": "Nature luxuriante, culture vivante",
    "Jordanie": "Petra, Wadi Rum, hospitalité légendaire",
    "Géorgie": "Caucase, gastronomie, vignobles",
    "Mexique": "Cenotes, pyramides, gastronomie UNESCO",
    "Pérou": "Machu Picchu, Amazonie, cuisine monde",
    "Australie": "Grande Barrière, Outback, surfing",
    "Corée du Sud": "K-culture, cuisine BBQ, technologie",
    "Espagne": "Flamenco, tapas, architecture moderniste",
    "Indonésie": "Bali, volcans, temples balinais",
}

@app.get("/recommendations")
def get_recommendations(user: User = Depends(require_user)):
    with Session(engine) as s:
        trips = s.exec(select(Trip).where(Trip.user_id == user.id)).all()
        visited = set(t.country for t in trips if t.country)

        # Find which regions user has visited
        visited_regions: set[str] = set()
        for region, countries in COUNTRY_REGIONS.items():
            if any(c in visited for c in countries):
                visited_regions.add(region)

        # Recommend from same regions, countries not yet visited
        recs: list[dict] = []
        for region in (visited_regions or set(COUNTRY_REGIONS.keys())):
            for c in COUNTRY_REGIONS.get(region, []):
                if c not in visited:
                    reason = COUNTRY_REASONS.get(c, f"Destination populaire en {region}")
                    recs.append({"country": c, "reason": reason, "region": region})

        # Dedupe and limit
        seen: set[str] = set()
        unique: list[dict] = []
        for r in recs:
            if r["country"] not in seen:
                seen.add(r["country"])
                unique.append(r)

        return unique[:6]
