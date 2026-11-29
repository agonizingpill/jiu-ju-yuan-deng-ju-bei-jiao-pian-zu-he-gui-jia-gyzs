from sqlalchemy import Boolean, CheckConstraint, Column, Float, ForeignKey, Integer, JSON, String, Table

from core.db import metadata


light_sheets = Table('light_sheets', metadata,
    Column('code', String(64), primary_key=True),
    Column('reel', String(160), ForeignKey('gel_reels.code'), nullable=False),
    Column('measured', JSON, nullable=False),
    Column('estimates', JSON, nullable=False),
    Column('estimate_version', Integer, nullable=False, default=0),
    Column('sealed', Boolean, nullable=False, default=False),
    CheckConstraint('estimate_version >= 0'),
)

light_readings = Table('light_readings', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('sheet', String(64), ForeignKey('light_sheets.code'), nullable=False),
    Column('band', Integer, nullable=False),
    Column('value', Float, nullable=False),
    Column('submitter', String(160), nullable=False),
    Column('status', String(16), nullable=False, default='active'),
    CheckConstraint('band >= 1 AND band <= 4'),
    CheckConstraint('value >= 0 AND value <= 1'),
    CheckConstraint("status IN ('active','disputed','accepted','rejected')"),
)
