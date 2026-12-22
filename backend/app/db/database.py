from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# to load SQLALCHEMY_DATABASE_URL from.env
import os
from dotenv import load_dotenv
load_dotenv()

# postgresql DB server link
DATABASE_URL =os.getenv("DATABASE_URL")

# postgresql coonection
#Supabase silently closes idle TCP connections after a few minutes, 
# leaving dead connections sitting in SQLAlchemy's pool.
engine = create_engine(DATABASE_URL,
                       pool_pre_ping=True,   # Sends a lightweight ping before reusing a connection; replaces dead ones
                       pool_recycle=300,     # Recycles connections every 5 min before Supabase drops them
                       )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()