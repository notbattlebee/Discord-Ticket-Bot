import os
from ..db import SessionLocal
from ..models import Config, Category

def parse_role_ids(csv_str: str):
    if not csv_str:
        return []
    return [int(x.strip()) for x in csv_str.split(',') if x.strip()]

def get_panel_config():
    session = SessionLocal()
    try:
        cfg = session.query(Config).first()
        if not cfg:
            cfg = Config()
            session.add(cfg)
            session.commit()
        return cfg
    finally:
        session.close()

def get_categories():
    session = SessionLocal()
    try:
        return session.query(Category).all()
    finally:
        session.close()
