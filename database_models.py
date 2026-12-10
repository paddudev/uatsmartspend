import enum

from sqlalchemy import Column, Integer, String, Float, ForeignKey, Text, DateTime, UniqueConstraint, Index
from sqlalchemy.sql import func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

Base = declarative_base()

class Capability(enum.Enum):
    READ = "read"
    CREATE = "create"
    MODIFY = "modify"
    UNMASK_PII = "unmask_pii"
    SOFT_DELETE = "soft_delete"

class capabilitymaster(Base):
    __tablename__ = "capabilitymaster"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    description = Column(String)
    tag = Column(String)
    
class NetworkAccess(enum.Enum):
    OPEN = "open"
    LIMITED = "limited"

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(100))
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[int] = mapped_column(default=1)
    network_access: Mapped[str] = mapped_column(String(20), nullable=False, default=NetworkAccess.OPEN.value, server_default=NetworkAccess.OPEN.value)
    ip_addresses: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    usergroup_fk: Mapped[int] = mapped_column(ForeignKey("usergroup.id"), nullable=False)
    profile_photo: Mapped[str | None] = mapped_column(Text, nullable=True)
    gender_fk: Mapped[int | None] = mapped_column(ForeignKey("commonmaster.id"), nullable=True)
    country_fk: Mapped[int | None] = mapped_column(ForeignKey("country.id"), nullable=True)
    pincode_fk: Mapped[int | None] = mapped_column(ForeignKey("pincode.id"), nullable=True)

    groups: Mapped[list[usergroup]] = relationship(back_populates="user", cascade="all, delete-orphan", foreign_keys="usergroup.userid_fk")

class usergroup(Base):
    __tablename__ = "usergroup"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(200))
    tag: Mapped[str] = mapped_column(String(50))
    userid_fk: Mapped[int] = mapped_column(ForeignKey("users.id") , nullable=False)
    capabilitymaster_fk: Mapped[dict] = mapped_column(JSONB, nullable=False)

    user: Mapped["User"] = relationship(back_populates="groups", foreign_keys=[userid_fk])
    
class commonmaster(Base):
    __tablename__ = "commonmaster"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    description = Column(String)
    tag = Column(String)
    userid_fk = Column(Integer, nullable=False)

class categorymaster(Base):
    __tablename__ = "categorymaster"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique = True, nullable=False, index=True)
    commonmaster_fk = Column(Integer, nullable=False)
    tag = Column(String)
    userid_fk = Column(Integer, nullable=False)

class productsandservices(Base):
    __tablename__ = "productsandservices"
    id= Column(Integer, primary_key=True, index=True)
    name = Column(String, unique = True, index=True, nullable=False)
    description = Column(String)
    userid_fk = Column(Integer, nullable=False)

    __table_args__ = (Index("uq_productsandservices_name_lower", func.lower(name), unique=True),)

class productsandservices_categories(Base):
    __tablename__ = "productsandservices_categories"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    productsandservices_fk: Mapped[int] = mapped_column(ForeignKey("productsandservices.id"), nullable=False)
    categorymaster_fk: Mapped[int] = mapped_column(ForeignKey("categorymaster.id"), nullable=False)

    __table_args__ = (UniqueConstraint("productsandservices_fk", "categorymaster_fk"),)

class productsandservices_brands(Base):
    __tablename__ = "productsandservices_brands"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    productsandservices_fk: Mapped[int] = mapped_column(ForeignKey("productsandservices.id"), nullable=False)
    brand_fk: Mapped[int] = mapped_column(ForeignKey("commonmaster.id"), nullable=False)

    __table_args__ = (UniqueConstraint("productsandservices_fk", "brand_fk"),)

class transactions(Base):
    __tablename__ = "transactions"
    id = Column(Integer, primary_key=True, index=True)
    amount = Column(Float, nullable=False)
    products_services_fk = Column(Integer, nullable=True)
    categorymaster_fk = Column(Integer, nullable=True)
    brand_fk = Column(Integer, nullable=True)
    transaction_date = Column(String, nullable=False)
    userid_fk = Column(Integer, nullable=False)
    note = Column(String)
    source = Column(String, nullable=False, default="manual", server_default="manual")
    bill_upload_fk = Column(Integer, nullable=True)
    raw_item_text = Column(Text, nullable=True)
    classification_confidence = Column(Float, nullable=True)

class bill_uploads(Base):
    __tablename__ = "bill_uploads"
    id = Column(Integer, primary_key=True, index=True)
    userid_fk = Column(Integer, nullable=False)
    file_data = Column(Text, nullable=False)
    file_type = Column(String, nullable=False)
    uploaded_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    status = Column(String, nullable=False, default="processed", server_default="processed")
    raw_ocr_text = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)

class bill_item_aliases(Base):
    __tablename__ = "bill_item_aliases"
    id = Column(Integer, primary_key=True, index=True)
    productsandservices_fk = Column(Integer, nullable=False)
    categorymaster_fk = Column(Integer, nullable=True)
    brand_fk = Column(Integer, nullable=True)
    userid_fk = Column(Integer, nullable=False)
    alias_text = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

class country(Base):
    __tablename__ = "country"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    country: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    flag: Mapped[str | None] = mapped_column(Text, nullable=True)
    country_code: Mapped[str] = mapped_column(String(3), unique=True, nullable=False)
    country_phone_code: Mapped[str] = mapped_column(String(3), unique=True, nullable=False)
    currency: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

class state(Base):
    __tablename__ = "state"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    state: Mapped[str] = mapped_column(String(25), unique=True, nullable=False)
    country_fk: Mapped[int] = mapped_column(ForeignKey("country.id"), nullable=False)

class district(Base):
    __tablename__ = "district"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    city: Mapped[str] = mapped_column(String(25), nullable=False)
    district: Mapped[str] = mapped_column(String(25), unique=True, nullable=False)
    tag: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    state_fk: Mapped[int] = mapped_column(ForeignKey("state.id"), nullable=False)

class pincode(Base):
    __tablename__ = "pincode"
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    pincode: Mapped[str] = mapped_column(String(6), nullable=False)
    district_fk: Mapped[int] = mapped_column(ForeignKey("district.id"), nullable=False)

# --- Markets module: trade suggestions for NSE stocks and MCX commodities ---

class market_instruments(Base):
    __tablename__ = "market_instruments"
    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, nullable=False, unique=True, index=True)
    name = Column(String, nullable=False)
    exchange = Column(String, nullable=False)            # NSE | MCX
    yahoo_ticker = Column(String, nullable=False)
    asset_type = Column(String, nullable=False)          # stock | commodity
    sector = Column(String, nullable=True)
    is_fno = Column(Integer, nullable=False, default=0, server_default="0")
    is_active = Column(Integer, nullable=False, default=1, server_default="1")

class market_signals(Base):
    __tablename__ = "market_signals"
    id = Column(Integer, primary_key=True, index=True)
    instrument_fk = Column(Integer, ForeignKey("market_instruments.id"), nullable=False, index=True)
    timeframe = Column(String, nullable=False, index=True)   # hourly | daily | weekly
    action = Column(String, nullable=False)                  # BUY | SHORT
    tier = Column(String, nullable=False, default="strong", server_default="strong")  # strong | watchlist
    confidence = Column(Float, nullable=False)
    technical_score = Column(Float, nullable=True)
    fundamental_score = Column(Float, nullable=True)
    entry = Column(Float, nullable=False)
    stop_loss = Column(Float, nullable=False)
    target = Column(Float, nullable=False)
    risk_reward = Column(Float, nullable=False)
    via_futures = Column(Integer, nullable=False, default=0, server_default="0")
    reasons = Column(JSONB, nullable=True)
    technicals = Column(JSONB, nullable=True)
    fundamentals = Column(JSONB, nullable=True)
    generated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    valid_until = Column(DateTime(timezone=True), nullable=False)
    is_stale = Column(Integer, nullable=False, default=0, server_default="0")

class market_fundamentals(Base):
    __tablename__ = "market_fundamentals"
    id = Column(Integer, primary_key=True, index=True)
    instrument_fk = Column(Integer, ForeignKey("market_instruments.id"), nullable=False, unique=True)
    score = Column(Float, nullable=True)
    sentiment = Column(Float, nullable=True)
    metrics = Column(JSONB, nullable=True)
    news = Column(JSONB, nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

class market_model_runs(Base):
    __tablename__ = "market_model_runs"
    id = Column(Integer, primary_key=True, index=True)
    timeframe = Column(String, nullable=False)
    trained_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    metrics = Column(JSONB, nullable=True)
    model_path = Column(String, nullable=True)

class market_jobs(Base):
    """Log of worker runs, also used as the queue for on-demand refresh requests."""
    __tablename__ = "market_jobs"
    id = Column(Integer, primary_key=True, index=True)
    job = Column(String, nullable=False)                 # scan_hourly | scan_daily | scan_weekly | fundamentals | train | universe
    status = Column(String, nullable=False)              # requested | running | done | failed
    requested_by = Column(Integer, nullable=True)
    detail = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
