"""Persistencia: SQLite en local, PostgreSQL en Render (variable DATABASE_URL)."""
import os
from pathlib import Path

from sqlalchemy import (Column, Float, Integer, MetaData, String, Table, Text,
                        create_engine, text)

RAIZ = Path(__file__).resolve().parent.parent


def _url():
    url = os.environ.get('DATABASE_URL', '').strip()
    if not url:
        return f"sqlite:///{RAIZ / 'riegoia.db'}"
    if url.startswith('postgres://'):
        url = 'postgresql://' + url[len('postgres://'):]
    if url.startswith('postgresql://'):
        url = 'postgresql+psycopg://' + url[len('postgresql://'):]
    return url


URL = _url()
engine = create_engine(URL, pool_pre_ping=True,
                       connect_args={'check_same_thread': False} if URL.startswith('sqlite') else {})
meta = MetaData()

usuarios = Table(
    'usuarios', meta,
    Column('id', Integer, primary_key=True),
    Column('email', String(254), unique=True, nullable=False),
    Column('creado', String(32), nullable=False),
)

envios = Table(
    'envios', meta,
    Column('id', Integer, primary_key=True),
    Column('creado', String(32), nullable=False),
    Column('hora_sim', String(5)),
    Column('tipo', String(20)),
    Column('asunto', String(200)),
    Column('cuerpo', Text),
    Column('destinatarios', Integer),
    Column('estado', String(80)),
)

instantaneas = Table(
    'instantaneas', meta,
    Column('id', Integer, primary_key=True),
    Column('fecha', String(10), index=True, nullable=False),
    Column('minuto', Integer, nullable=False),
    Column('lote', Integer, nullable=False),
    Column('soil_moisture', Float), Column('temperature', Float), Column('air_humidity', Float),
    Column('water_level', Float), Column('N', Float),
    Column('prob', Float), Column('prob_suelo', Float), Column('prob_ambiental', Float),
    Column('estado', String(10)), Column('agua_m3', Float), Column('agua_mm', Float),
    Column('riego_restante', Integer),
)

eventos = Table(
    'eventos', meta,
    Column('id', Integer, primary_key=True),
    Column('fecha', String(10), index=True, nullable=False),
    Column('minuto', Integer, nullable=False),
    Column('lote', Integer, nullable=False),
    Column('tipo', String(20), nullable=False),
    Column('texto', String(200)),
    Column('agua_m3', Float),
)


def crear_tablas():
    meta.create_all(engine)
    if engine.dialect.name == 'postgresql':
        # bases creadas con la primera versión: eventos.tipo era VARCHAR(10) y no cabe «abastecimiento»
        with engine.begin() as cx:
            largo = cx.execute(text("SELECT character_maximum_length FROM information_schema.columns "
                                    "WHERE table_name = 'eventos' AND column_name = 'tipo'")).scalar()
            if largo is not None and largo < 20:
                cx.execute(text('ALTER TABLE eventos ALTER COLUMN tipo TYPE VARCHAR(20)'))
