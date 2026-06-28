import os
from sqlmodel import create_engine, SQLModel, Session

# Sur Railway, on monte un volume sur /data pour persister la base SQLite.
# En local, on utilise le dossier courant.
_data_dir = os.getenv("DATA_DIR", ".")
_default_db = f"sqlite:///{_data_dir}/wanderlust.db"
DATABASE_URL = os.getenv("DATABASE_URL", _default_db)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, echo=False, connect_args=connect_args)


def init_db():
    SQLModel.metadata.create_all(engine)
