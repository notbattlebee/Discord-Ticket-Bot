from sqlalchemy import Column, Integer, BigInteger, String, Text, TIMESTAMP, func
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()

class Config(Base):
    __tablename__ = 'config'
    id = Column(Integer, primary_key=True)
    panel_title = Column(Text, default='Support')
    panel_description = Column(Text, default='Please select the ticket category that applies to your situation:')
    panel_color = Column(String(7), default='#9b59b6')
    panel_image_url = Column(Text)
    panel_thumb_url = Column(Text)
    panel_footer = Column(Text)

class Category(Base):
    __tablename__ = 'categories'
    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    channel_prefix = Column(String(50), default='ticket')
    staff_role_ids = Column(Text)  # CSV of role IDs
    created_at = Column(TIMESTAMP, server_default=func.now())

class Ticket(Base):
    __tablename__ = 'tickets'
    id = Column(Integer, primary_key=True)
    ticket_number = Column(BigInteger, nullable=False, unique=True)
    channel_id = Column(BigInteger)
    opener_id = Column(BigInteger, nullable=False)
    category_id = Column(Integer)
    status = Column(String(32), default='open')
    claimed_by_id = Column(BigInteger)
    created_at = Column(TIMESTAMP, server_default=func.now())
    closed_at = Column(TIMESTAMP)

class Transcript(Base):
    __tablename__ = 'transcripts'
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer)
    transcript_text = Column(Text)
    file_path = Column(Text)
    closed_by_id = Column(BigInteger)
    created_at = Column(TIMESTAMP, server_default=func.now())
