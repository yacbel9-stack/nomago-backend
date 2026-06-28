from typing import Optional
from datetime import datetime
from sqlmodel import SQLModel, Field


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(unique=True, index=True)
    email: str = Field(unique=True)
    full_name: Optional[str] = None
    bio: Optional[str] = None
    avatar_url: Optional[str] = None
    hashed_password: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    countries_visited: int = Field(default=0)


class Trip(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    title: str
    description: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    cover_image: Optional[str] = None
    is_public: bool = Field(default=True)
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    likes_count: int = Field(default=0)
    views_count: int = Field(default=0)


class Experience(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    trip_id: int = Field(foreign_key="trip.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    title: str
    description: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    location_name: Optional[str] = None
    rating: Optional[float] = None
    category: Optional[str] = None
    photo: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Like(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    trip_id: int = Field(foreign_key="trip.id")
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Follow(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    follower_id: int = Field(foreign_key="user.id")
    following_id: int = Field(foreign_key="user.id")
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Comment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    trip_id: int = Field(foreign_key="trip.id")
    user_id: int = Field(foreign_key="user.id")
    content: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class ExperienceComment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    experience_id: int = Field(foreign_key="experience.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    content: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class ExperienceReaction(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    experience_id: int = Field(foreign_key="experience.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    emoji: str         # ❤️ 🔥 😍 😂 👏 🙏 💯 😮
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Notification(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)   # destinataire
    actor_id: Optional[int] = Field(default=None, foreign_key="user.id")  # qui a agi
    type: str          # like | comment | exp_comment | booking_request | booking_confirmed | booking_cancelled | follow
    trip_id: Optional[int] = Field(default=None, foreign_key="trip.id")
    experience_id: Optional[int] = None
    booking_id: Optional[int] = None
    message: str
    read: bool = Field(default=False)
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


# ─── Pro / Business  (abonnement 19 $/mois — 0% commission sur les réservations) ──

SUBSCRIPTION_PRICE = 19.0   # USD/mois

class Business(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", unique=True)
    name: str
    type: str                          # restaurant | agency | hotel | activity
    description: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    logo: Optional[str] = None
    verified: bool = Field(default=False)
    subscription_active: bool = Field(default=False)
    subscription_until: Optional[str] = None       # ISO date d'expiration
    total_revenue: float = Field(default=0.0)      # cumul encaissé (100% au pro)
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class ProOffer(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    title: str
    description: Optional[str] = None
    category: str                      # trip | meal | excursion | stay | activity
    price: float                       # USD par personne
    currency: str = Field(default="USD")
    duration: Optional[str] = None
    max_people: int = Field(default=10)
    available: bool = Field(default=True)
    cover_image: Optional[str] = None
    destination: Optional[str] = None
    includes: Optional[str] = None     # JSON list
    bookings_count: int = Field(default=0)
    rating_avg: Optional[float] = None
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    sender_id: int = Field(foreign_key="user.id", index=True)
    receiver_id: int = Field(foreign_key="user.id", index=True)
    content: str
    read: bool = Field(default=False)
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Expense(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    trip_id: int = Field(foreign_key="trip.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    amount: float
    currency: str = Field(default="EUR")
    category: str   # transport | hébergement | restauration | activité | shopping | autre
    description: Optional[str] = None
    expense_date: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class ChecklistItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    trip_id: int = Field(foreign_key="trip.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    text: str
    checked: bool = Field(default=False)
    category: str = Field(default="général")
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Story(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    content: Optional[str] = None
    photo_url: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    expires_at: str
    views_count: int = Field(default=0)
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Bookmark(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    trip_id: int = Field(foreign_key="trip.id", index=True)
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class Booking(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    offer_id: int = Field(foreign_key="prooffer.id", index=True)
    business_id: int = Field(foreign_key="business.id")
    user_id: int = Field(foreign_key="user.id")
    people_count: int = Field(default=1)
    unit_price: float
    total_price: float                 # unit_price × people_count (100% au pro)
    status: str = Field(default="pending")   # pending | confirmed | cancelled | completed
    message: Optional[str] = None
    travel_date: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    review_rating: Optional[float] = None
    review_text: Optional[str] = None
