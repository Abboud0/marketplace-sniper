import os
from datetime import datetime
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker, relationship

# 1) Where the database lives (SQLite file in the project folder)
DB_URL = os.getenv("DB_URL", "sqlite:///sniper.db")

# 2) Make an engine (the connection to the DB) and a session factory
engine = create_engine(DB_URL, echo=False, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

# 3) Base class for our models
Base = declarative_base()

# 4) Tables (models)

class Search(Base):
    __tablename__ = "searches"
    
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    rss_urls = Column(Text, nullable=False) # comma separated RSS urls
    keywords = Column(Text, default="") # comma separated
    block_words = Column(Text, default="") #comma separated
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # 1-to-many: a Search has many Listings
    listings = relationship("Listing", back_populates="search", cascade="all, delete-orphan")
    
    # tiny helpers to get lists from the comma-separated strings
    def keyword_list(self):
        return[k.strip().lower() for k in (self.keywords or "").split(",") if k.strip()]
    
    def block_list(self):
        return [k.strip().lower() for k in (self.block_words or "").split(",") if k.strip()]
    
class Listing(Base):
    __tablename__ = "listings"
    
    id = Column(Integer, primary_key=True)
    search_id = Column(Integer, ForeignKey("searches.id"))
    source = Column(String(120)) # e.g Craigslist.org
    title = Column(Text)
    link = Column(Text, unique=True)  # unique so we don’t store dupes
    price = Column(String(40))
    location = Column(String(120))
    posted_at = Column(DateTime) # from feed
    seen_at = Column(DateTime, default=datetime.utcnow)
    alerted = Column(Boolean, default=False)
    
    # back-reference to the parent Search
    search = relationship("Search", back_populates="listings")
    

# 5) Actually create the tables if they don't exist yet
Base.metadata.create_all(engine)


# What this code does (super short):

  #  engine / SessionLocal: how we talk to the DB.

  #  Base: SQLAlchemy base class for models.

  #  Search: saves your search settings.

  #  Listing: stores individual results.

  #  create_all: makes the tables once on import.


    