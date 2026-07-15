#!/usr/bin/env python3
"""
Supply Chain Disruption Agent
Dual Mode: Demo & Real | Single Port | Full Dashboard Control
No .env editing required - everything controlled via web dashboard.
"""

import os
import sys
import random
import asyncio
import warnings
import enum
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any, Tuple
from collections import defaultdict
from dataclasses import dataclass
from abc import ABC, abstractmethod

import httpx
from fastapi import FastAPI, Depends, HTTPException, Request, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Boolean, Text, 
    ForeignKey, Enum, select, func, desc, update, delete, case
)
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

warnings.filterwarnings("ignore")

# ═══════════════════════════════════════════════════════════════
# GLOBAL MODE STATE
# ═══════════════════════════════════════════════════════════════

ACTIVE_MODE = "demo"  # "demo" or "real"

def get_mode():
    return ACTIVE_MODE

def set_mode(mode: str):
    global ACTIVE_MODE
    if mode not in ("demo", "real"):
        raise ValueError("Mode must be 'demo' or 'real'")
    ACTIVE_MODE = mode

# ═══════════════════════════════════════════════════════════════
# DATABASE (Dual: demo_supply_chain.db + real_supply_chain.db)
# ═══════════════════════════════════════════════════════════════

Base = declarative_base()

demo_engine = create_async_engine("sqlite+aiosqlite:///./data/demo_supply_chain.db", echo=False)
real_engine = create_async_engine("sqlite+aiosqlite:///./data/real_supply_chain.db", echo=False)

demo_session = async_sessionmaker(demo_engine, class_=AsyncSession, expire_on_commit=False)
real_session = async_sessionmaker(real_engine, class_=AsyncSession, expire_on_commit=False)

def get_db_session():
    return demo_session() if ACTIVE_MODE == "demo" else real_session()

async def get_db():
    async with get_db_session() as session:
        yield session

async def init_dbs():
    async with demo_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with real_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

# ═══════════════════════════════════════════════════════════════
# SQLALCHEMY MODELS
# ═══════════════════════════════════════════════════════════════

class RiskLevel(enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

class POStatus(enum.Enum):
    DRAFT = "draft"
    SENT = "sent"
    CONFIRMED = "confirmed"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"

class ShipmentStatus(enum.Enum):
    PENDING = "pending"
    IN_TRANSIT = "in_transit"
    DELAYED = "delayed"
    DELIVERED = "delivered"

class AppSetting(Base):
    __tablename__ = "app_settings"
    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, index=True, nullable=False)
    value = Column(Text, nullable=True)
    category = Column(String, default="general")  # shopify, smtp, agent, general
    description = Column(String, nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

class SKU(Base):
    __tablename__ = "skus"
    id = Column(Integer, primary_key=True)
    shopify_variant_id = Column(String, unique=True, index=True)
    sku_code = Column(String, unique=True, index=True)
    name = Column(String)
    current_stock = Column(Integer, default=0)
    reserved_stock = Column(Integer, default=0)
    reorder_point = Column(Integer, default=0)
    safety_stock_days = Column(Integer, default=7)
    avg_daily_demand = Column(Float, default=0.0)
    primary_supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=True)
    backup_supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=True)
    warehouse_location = Column(String, default="MAIN")
    alternate_warehouse = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

class Supplier(Base):
    __tablename__ = "suppliers"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    contact_email = Column(String)
    api_endpoint = Column(String, nullable=True)
    api_key = Column(String, nullable=True)
    lead_time_days = Column(Integer, default=7)
    min_order_qty = Column(Integer, default=1)
    is_backup = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    reliability_score = Column(Float, default=0.95)
    created_at = Column(DateTime, server_default=func.now())

class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id = Column(Integer, primary_key=True)
    sku_id = Column(Integer, ForeignKey("skus.id"))
    supplier_id = Column(Integer, ForeignKey("suppliers.id"))
    quantity = Column(Integer)
    unit_cost = Column(Float, default=0.0)
    status = Column(String(20), default="draft")
    created_at = Column(DateTime, server_default=func.now())
    sent_at = Column(DateTime, nullable=True)
    expected_delivery = Column(DateTime, nullable=True)
    actual_delivery = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)

class Shipment(Base):
    __tablename__ = "shipments"
    id = Column(Integer, primary_key=True)
    po_id = Column(Integer, ForeignKey("purchase_orders.id"))
    tracking_number = Column(String, nullable=True)
    carrier = Column(String, nullable=True)
    status = Column(String(20), default="pending")
    current_location = Column(String, nullable=True)
    estimated_arrival = Column(DateTime, nullable=True)
    actual_arrival = Column(DateTime, nullable=True)
    last_checked = Column(DateTime, nullable=True)
    delay_hours = Column(Integer, default=0)

class RiskLog(Base):
    __tablename__ = "risk_logs"
    id = Column(Integer, primary_key=True)
    sku_id = Column(Integer, ForeignKey("skus.id"))
    risk_level = Column(String(20))
    days_of_stock_remaining = Column(Float)
    predicted_stockout_date = Column(DateTime, nullable=True)
    recommended_action = Column(String, nullable=True)
    action_taken = Column(String, nullable=True)
    resolved = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())

class ActivityLog(Base):
    __tablename__ = "activity_logs"
    id = Column(Integer, primary_key=True)
    mode = Column(String, default="demo")
    action = Column(String)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

class NegotiationLog(Base):
    __tablename__ = "negotiation_logs"
    id = Column(Integer, primary_key=True)
    sku_id = Column(Integer, ForeignKey("skus.id"))
    supplier_id = Column(Integer, ForeignKey("suppliers.id"))
    message_sent = Column(Text)
    response_received = Column(Text, nullable=True)
    status = Column(String, default="pending")
    po_created = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())
    responded_at = Column(DateTime, nullable=True)

# ═══════════════════════════════════════════════════════════════
# SETTINGS MANAGER (DB-backed, no .env needed)
# ═══════════════════════════════════════════════════════════════

DEFAULT_SETTINGS = {
    # Shopify
    "shopify_shop_name": "",
    "shopify_api_key": "",
    "shopify_api_password": "",
    "shopify_api_version": "2024-07",
    # SMTP
    "smtp_host": "smtp.gmail.com",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "email_from": "Supply Chain Agent <agent@company.com>",
    # Agent
    "safety_stock_days": "7",
    "forecast_days": "14",
    "top_sku_count": "20",
    "check_interval_hours": "24",
}

class SettingsManager:
    """All settings stored in SQLite. No .env file needed."""

    @staticmethod
    async def init_defaults(db: AsyncSession):
        """Seed default settings if table is empty."""
        result = await db.execute(select(func.count()).select_from(AppSetting))
        if result.scalar() == 0:
            for key, value in DEFAULT_SETTINGS.items():
                category = "shopify" if key.startswith("shopify") else "smtp" if key.startswith("smtp") or key == "email_from" else "agent"
                db.add(AppSetting(key=key, value=value, category=category))
            await db.commit()

    @staticmethod
    async def get(db: AsyncSession, key: str, default: str = "") -> str:
        result = await db.execute(select(AppSetting).where(AppSetting.key == key))
        setting = result.scalar_one_or_none()
        return setting.value if setting and setting.value is not None else default

    @staticmethod
    async def set(db: AsyncSession, key: str, value: str):
        result = await db.execute(select(AppSetting).where(AppSetting.key == key))
        setting = result.scalar_one_or_none()
        if setting:
            setting.value = value
        else:
            category = "shopify" if key.startswith("shopify") else "smtp" if key.startswith("smtp") or key == "email_from" else "agent"
            db.add(AppSetting(key=key, value=value, category=category))
        await db.commit()

    @staticmethod
    async def get_all(db: AsyncSession) -> Dict[str, str]:
        result = await db.execute(select(AppSetting))
        return {s.key: (s.value or "") for s in result.scalars().all()}

    @staticmethod
    async def get_int(db: AsyncSession, key: str, default: int = 0) -> int:
        val = await SettingsManager.get(db, key, str(default))
        try:
            return int(val)
        except:
            return default

    @staticmethod
    async def get_float(db: AsyncSession, key: str, default: float = 0.0) -> float:
        val = await SettingsManager.get(db, key, str(default))
        try:
            return float(val)
        except:
            return default

# ═══════════════════════════════════════════════════════════════
# PYDANTIC API MODELS
# ═══════════════════════════════════════════════════════════════

class SKUPublic(BaseModel):
    id: int
    sku_code: str
    name: str
    current_stock: int
    reserved_stock: int
    reorder_point: int
    avg_daily_demand: float
    warehouse_location: str
    alternate_warehouse: Optional[str] = None
    primary_supplier_id: Optional[int] = None
    backup_supplier_id: Optional[int] = None
    is_active: bool
    updated_at: Optional[datetime] = None
    class Config:
        from_attributes = True

class SupplierPublic(BaseModel):
    id: int
    name: str
    contact_email: str
    lead_time_days: int
    is_backup: bool
    reliability_score: float
    is_active: bool
    class Config:
        from_attributes = True

class POPublic(BaseModel):
    id: int
    sku_id: int
    supplier_id: int
    quantity: int
    unit_cost: float
    status: str
    expected_delivery: Optional[datetime] = None
    created_at: datetime
    class Config:
        from_attributes = True

class ShipmentPublic(BaseModel):
    id: int
    po_id: int
    tracking_number: Optional[str] = None
    carrier: Optional[str] = None
    status: str
    current_location: Optional[str] = None
    estimated_arrival: Optional[datetime] = None
    delay_hours: int
    last_checked: Optional[datetime] = None
    class Config:
        from_attributes = True

class DashboardSummary(BaseModel):
    total_skus: int
    at_risk_skus: int
    critical_skus: int
    active_pos: int
    delayed_shipments: int
    last_check: Optional[datetime] = None
    mode: str

class SettingPublic(BaseModel):
    key: str
    value: Optional[str] = None
    category: str
    description: Optional[str] = None
    updated_at: Optional[datetime] = None

class SettingsUpdate(BaseModel):
    shopify_shop_name: str = ""
    shopify_api_key: str = ""
    shopify_api_password: str = ""
    shopify_api_version: str = "2024-07"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: str = "587"
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = ""
    safety_stock_days: str = "7"
    forecast_days: str = "14"
    top_sku_count: str = "20"
    check_interval_hours: str = "24"

# ═══════════════════════════════════════════════════════════════
# SHOPIFY CLIENT
# ═══════════════════════════════════════════════════════════════

class ShopifyClient:
    def __init__(self, db: AsyncSession):
        self.is_demo = get_mode() == "demo"
        self.db = db

    async def _load_creds(self):
        self.shop_name = await SettingsManager.get(self.db, "shopify_shop_name")
        self.api_key = await SettingsManager.get(self.db, "shopify_api_key")
        self.password = await SettingsManager.get(self.db, "shopify_api_password")
        self.version = await SettingsManager.get(self.db, "shopify_api_version", "2024-07")
        self.base_url = f"https://{self.shop_name}/admin/api/{self.version}"
        self.auth = (self.api_key, self.password)

    async def _request(self, endpoint: str, params: Optional[dict] = None) -> dict:
        if self.is_demo:
            return self._mock_response(endpoint, params)
        await self._load_creds()
        if not all([self.shop_name, self.api_key, self.password]):
            raise HTTPException(400, "Shopify credentials not configured. Add them in Settings > Shopify.")
        url = f"{self.base_url}/{endpoint}"
        async with httpx.AsyncClient() as client:
            resp = await client.get(url, auth=self.auth, params=params, timeout=30.0)
            resp.raise_for_status()
            return resp.json()

    def _mock_response(self, endpoint: str, params: Optional[dict] = None) -> dict:
        if "products" in endpoint:
            return {"products": [{"id": 1001+i, "title": f"Product {i+1}", "variants": [{"id": 2001+i, "sku": f"SKU-{1001+i}", "inventory_quantity": random.randint(5, 500), "price": str(random.randint(20, 200))}]} for i in range(25)]}
        elif "orders" in endpoint:
            orders = []
            for i in range(50):
                date = (datetime.now() - timedelta(days=random.randint(0, 90))).isoformat()
                orders.append({"id": 3000+i, "created_at": date, "line_items": [{"variant_id": random.randint(2001, 2025), "quantity": random.randint(1, 5), "sku": f"SKU-{random.randint(1001, 1025)}"}]})
            return {"orders": orders}
        elif "inventory_levels" in endpoint:
            return {"inventory_levels": [{"available": random.randint(10, 300), "inventory_item_id": random.randint(5000, 5100)}]}
        return {}

    async def get_all_products(self) -> List[Dict]:
        data = await self._request("products.json", {"limit": 250})
        return data.get("products", [])

    async def get_orders(self, days: int = 90) -> List[Dict]:
        if self.is_demo:
            data = await self._request("orders.json")
        else:
            created_at_min = (datetime.now() - timedelta(days=days)).isoformat()
            data = await self._request("orders.json", {"created_at_min": created_at_min, "limit": 250, "status": "any"})
        return data.get("orders", [])

    def get_demand_history(self, orders: List[Dict], sku_code: str) -> List[Tuple[datetime, int]]:
        history = []
        for order in orders:
            date = datetime.fromisoformat(order["created_at"].replace("Z", "+00:00"))
            for item in order.get("line_items", []):
                if item.get("sku") == sku_code:
                    history.append((date, item.get("quantity", 0)))
        return sorted(history, key=lambda x: x[0])

# ═══════════════════════════════════════════════════════════════
# SUPPLIER MANAGER
# ═══════════════════════════════════════════════════════════════

@dataclass
class SupplierQuote:
    supplier_id: int
    available_qty: int
    unit_price: float
    lead_time_days: int
    valid_until: str

class BaseSupplierAPI(ABC):
    @abstractmethod
    async def check_availability(self, sku_code: str, qty: int) -> SupplierQuote:
        pass
    @abstractmethod
    async def place_order(self, sku_code: str, qty: int, notes: str = "") -> Dict:
        pass
    @abstractmethod
    async def get_order_status(self, order_id: str) -> Dict:
        pass
    @abstractmethod
    async def get_shipment_tracking(self, order_id: str) -> Dict:
        pass

class MockSupplierAPI(BaseSupplierAPI):
    def __init__(self, supplier_id: int, supplier_name: str, base_lead_time: int = 7):
        self.supplier_id = supplier_id
        self.supplier_name = supplier_name
        self.base_lead_time = base_lead_time
        self._orders = {}
        self._order_counter = 1000

    async def check_availability(self, sku_code: str, qty: int) -> SupplierQuote:
        await asyncio.sleep(0.1)
        available = random.randint(qty, qty + 500) if random.random() > 0.1 else 0
        return SupplierQuote(
            supplier_id=self.supplier_id,
            available_qty=available,
            unit_price=round(random.uniform(5, 50), 2),
            lead_time_days=self.base_lead_time + random.randint(-2, 3),
            valid_until="2026-12-31"
        )

    async def place_order(self, sku_code: str, qty: int, notes: str = "") -> Dict:
        await asyncio.sleep(0.2)
        self._order_counter += 1
        order_id = f"PO-{self.supplier_name[:3].upper()}-{self._order_counter}"
        self._orders[order_id] = {"order_id": order_id, "status": "confirmed", "sku": sku_code, "qty": qty}
        return {"success": True, "order_id": order_id, "estimated_delivery_days": self.base_lead_time + random.randint(0, 2)}

    async def get_order_status(self, order_id: str) -> Dict:
        return {"order_id": order_id, "status": random.choice(["processing", "shipped", "in_transit"]), "progress_percent": random.randint(20, 90)}

    async def get_shipment_tracking(self, order_id: str) -> Dict:
        return {
            "order_id": order_id,
            "tracking_number": f"TRK{random.randint(100000, 999999)}",
            "carrier": random.choice(["FedEx", "UPS", "DHL"]),
            "status": random.choice(["picked", "in_transit", "customs", "out_for_delivery"]),
            "location": random.choice(["Shanghai", "Los Angeles", "Memphis", "Chicago"]),
            "estimated_arrival": f"{random.randint(1, 5)} days"
        }

class SupplierManager:
    def __init__(self):
        self.apis: Dict[int, BaseSupplierAPI] = {}
        self.is_demo = get_mode() == "demo"

    def register_supplier(self, supplier_id: int, name: str, lead_time: int, is_real: bool = False):
        if is_real and not self.is_demo:
            pass
        else:
            self.apis[supplier_id] = MockSupplierAPI(supplier_id, name, lead_time)

    def get_api(self, supplier_id: int) -> Optional[BaseSupplierAPI]:
        return self.apis.get(supplier_id)

    async def check_all_suppliers(self, sku_code: str, qty: int, supplier_ids: List[int]) -> List[SupplierQuote]:
        quotes = []
        for sid in supplier_ids:
            api = self.get_api(sid)
            if api:
                try:
                    quote = await api.check_availability(sku_code, qty)
                    if quote.available_qty >= qty:
                        quotes.append(quote)
                except Exception:
                    pass
        return sorted(quotes, key=lambda x: x.lead_time_days)

# ═══════════════════════════════════════════════════════════════
# FORECASTER
# ═══════════════════════════════════════════════════════════════

def _mean(values):
    if not values:
        return 0.0
    return sum(values) / len(values)

class DemandForecaster:
    def __init__(self, method: str = "ensemble"):
        self.method = method

    def _aggregate_daily(self, history: List[Tuple[datetime, int]]) -> Dict[datetime, int]:
        daily = defaultdict(int)
        for date, qty in history:
            day = date.replace(hour=0, minute=0, second=0, microsecond=0)
            daily[day] += qty
        return dict(sorted(daily.items()))

    def _moving_average(self, values: list, window: int = 7) -> float:
        if len(values) == 0: return 0.0
        if len(values) < window: return float(_mean(values))
        return float(_mean(values[-window:]))

    def _exponential_smoothing(self, values: list, alpha: float = 0.3) -> float:
        if len(values) == 0: return 0.0
        result = values[0]
        for val in values[1:]:
            result = alpha * val + (1 - alpha) * result
        return float(result)

    def _linear_regression_forecast(self, values: list, days_ahead: int = 7) -> float:
        if len(values) < 3: return self._moving_average(values)
        # Pure Python linear regression: y = mx + b
        x = [float(i) for i in range(len(values))]
        y = [float(v) for v in values]
        n = len(x)
        sum_x = sum(x)
        sum_y = sum(y)
        sum_xy = sum(xi * yi for xi, yi in zip(x, y))
        sum_x2 = sum(xi * xi for xi in x)
        m = (n * sum_xy - sum_x * sum_y) / (n * sum_x2 - sum_x * sum_x)
        b = (sum_y - m * sum_x) / n
        future_x = float(len(values) + days_ahead - 1)
        prediction = m * future_x + b
        return max(0.0, float(prediction))

    def forecast(self, history: List[Tuple[datetime, int]], days_ahead: int = 14) -> Dict[str, float]:
        daily = self._aggregate_daily(history)
        if not daily:
            return {"avg_daily": 0.0, "forecast_7": 0.0, "forecast_14": 0.0, "forecast_30": 0.0, "confidence": 0.0}
        values = list(daily.values())
        avg_daily = float(_mean(values))
        if self.method == "ma":
            daily_pred = self._moving_average(values)
        elif self.method == "exp":
            daily_pred = self._exponential_smoothing(values)
        elif self.method == "linear":
            daily_pred = self._linear_regression_forecast(values, days_ahead=7)
        else:
            ma = self._moving_average(values)
            exp = self._exponential_smoothing(values)
            lin = self._linear_regression_forecast(values, days_ahead=7)
            daily_pred = (ma + exp + lin) / 3
        daily_pred = max(0.0, daily_pred)
        confidence = min(1.0, len(values) / 30.0)
        return {
            "avg_daily": round(avg_daily, 2),
            "forecast_7": round(daily_pred * 7, 2),
            "forecast_14": round(daily_pred * 14, 2),
            "forecast_30": round(daily_pred * 30, 2),
            "confidence": round(confidence, 2)
        }

# ═══════════════════════════════════════════════════════════════
# RISK ENGINE
# ═══════════════════════════════════════════════════════════════

class RiskEngine:
    def __init__(self, safety_stock_days: int = 7):
        self.safety_stock_days = safety_stock_days

    def calculate_stockout_risk(self, current_stock, reserved_stock, avg_daily_demand, forecast_7, forecast_14, lead_time_days, safety_stock_days):
        available_stock = max(0, current_stock - reserved_stock)
        if avg_daily_demand <= 0:
            days_remaining = 999
        else:
            blended_daily = (avg_daily_demand + (forecast_7 / 7)) / 2
            days_remaining = available_stock / blended_daily
        critical_threshold = lead_time_days + safety_stock_days
        warning_threshold = critical_threshold + 7
        if days_remaining <= critical_threshold:
            risk = RiskLevel.CRITICAL
        elif days_remaining <= warning_threshold:
            risk = RiskLevel.HIGH
        elif days_remaining <= warning_threshold + 7:
            risk = RiskLevel.MEDIUM
        else:
            risk = RiskLevel.LOW
        predicted_stockout = None
        if avg_daily_demand > 0:
            predicted_stockout = datetime.now() + timedelta(days=int(days_remaining))
        return risk, round(days_remaining, 1), predicted_stockout

    def get_recommended_action(self, risk: RiskLevel, sku: SKU, has_backup: bool) -> str:
        if risk == RiskLevel.CRITICAL:
            if has_backup:
                return f"URGENT: Create emergency PO with backup supplier for {sku.sku_code}. Consider air freight."
            return f"URGENT: Source emergency supplier for {sku.sku_code}. Stockout imminent."
        elif risk == RiskLevel.HIGH:
            return f"Create PO with primary supplier for {sku.sku_code}. Expedite if possible."
        elif risk == RiskLevel.MEDIUM:
            return f"Monitor {sku.sku_code} closely. Prepare PO draft."
        return "No action needed."

# ═══════════════════════════════════════════════════════════════
# EMAILER
# ═══════════════════════════════════════════════════════════════

class Emailer:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.is_demo = get_mode() == "demo"

    async def _load_creds(self):
        self.host = await SettingsManager.get(self.db, "smtp_host", "smtp.gmail.com")
        self.port = await SettingsManager.get_int(self.db, "smtp_port", 587)
        self.user = await SettingsManager.get(self.db, "smtp_user")
        self.password = await SettingsManager.get(self.db, "smtp_password")
        self.from_addr = await SettingsManager.get(self.db, "email_from", "Supply Chain Agent <agent@company.com>")

    async def send_email(self, to: str, subject: str, body: str, html: bool = False) -> bool:
        if self.is_demo:
            print(f"\n[DEMO EMAIL]\nTo: {to}\nSubject: {subject}\n{'='*40}\n{body}\n{'='*40}\n")
            return True
        await self._load_creds()
        if not all([self.host, self.user, self.password]):
            print("SMTP not configured. Email skipped.")
            return False
        try:
            msg = MIMEMultipart()
            msg["From"] = self.from_addr
            msg["To"] = to
            msg["Subject"] = subject
            content_type = "html" if html else "plain"
            msg.attach(MIMEText(body, content_type))
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, self._sync_send, to, msg)
            return True
        except Exception as e:
            print(f"Email failed: {e}")
            return False

    def _sync_send(self, to: str, msg: MIMEMultipart):
        with smtplib.SMTP(self.host, self.port) as server:
            server.starttls()
            server.login(self.user, self.password)
            server.sendmail(self.from_addr, [to], msg.as_string())

    async def send_stockout_alert(self, to: List[str], sku_code: str, sku_name: str, days_remaining: float):
        subject = f"CRITICAL: Stockout Risk - {sku_code}"
        body = f"ALERT: {sku_code} ({sku_name}) is at risk of stockout.\nDays remaining: {days_remaining}\nAction required: Create emergency PO or activate backup supplier."
        for recipient in to:
            await self.send_email(recipient, subject, body)

    async def send_po_confirmation(self, to: str, po_id: int, sku_code: str, qty: int, supplier: str):
        subject = f"PO Confirmed: {po_id} - {sku_code}"
        body = f"Purchase Order Confirmed\n\nPO ID: {po_id}\nSKU: {sku_code}\nQuantity: {qty}\nSupplier: {supplier}\n\nAuto-generated by Supply Chain Agent."
        await self.send_email(to, subject, body)

    async def send_delay_alert(self, to: List[str], tracking: str, delay_hours: int, sku_code: str):
        subject = f"SHIPMENT DELAYED: {tracking} - {sku_code}"
        body = f"Shipment Delay Alert\n\nTracking: {tracking}\nSKU: {sku_code}\nDelay: {delay_hours} hours\n\nRerouting from alternate warehouse initiated if available.\n\nSupply Chain Agent"
        for recipient in to:
            await self.send_email(recipient, subject, body)

# ═══════════════════════════════════════════════════════════════
# NEGOTIATOR
# ═══════════════════════════════════════════════════════════════

class AutoNegotiator:
    def __init__(self, emailer: Emailer, supplier_manager: SupplierManager):
        self.emailer = emailer
        self.supplier_manager = supplier_manager

    async def negotiate_with_backup(self, db: AsyncSession, sku: SKU, qty_needed: int, urgency: str = "high"):
        if not sku.backup_supplier_id:
            return None
        result = await db.execute(select(Supplier).where(Supplier.id == sku.backup_supplier_id))
        backup = result.scalar_one_or_none()
        if not backup or not backup.is_active:
            return None
        api = self.supplier_manager.get_api(backup.id)
        if not api:
            return None
        quote = await api.check_availability(sku.sku_code, qty_needed)
        if quote.available_qty < qty_needed:
            await self._send_negotiation_email(db, sku, backup, qty_needed, quote, partial=True)
            return None
        negotiation_result = await self._send_negotiation_email(db, sku, backup, qty_needed, quote, partial=False, urgency=urgency)
        if negotiation_result.get("accepted", True):
            po = PurchaseOrder(
                sku_id=sku.id,
                supplier_id=backup.id,
                quantity=qty_needed,
                unit_cost=quote.unit_price,
                status="confirmed",
                expected_delivery=datetime.now() + timedelta(days=quote.lead_time_days),
                notes=f"Auto-negotiated. Urgency: {urgency}"
            )
            db.add(po)
            await db.commit()
            await db.refresh(po)
            return {"po_id": po.id, "supplier": backup.name, "quantity": qty_needed, "unit_cost": quote.unit_price, "lead_time": quote.lead_time_days, "status": "confirmed"}
        return None

    async def _send_negotiation_email(self, db: AsyncSession, sku: SKU, supplier: Supplier, qty: int, quote: object, partial: bool = False, urgency: str = "high"):
        subject = f"URGENT: Emergency PO Request - {sku.sku_code}" if urgency == "high" else f"PO Request - {sku.sku_code}"
        if partial:
            body = f"Hi {supplier.name} Team,\n\nCritical stockout risk for {sku.name} ({sku.sku_code}).\nNeed {qty} units, you have {quote.available_qty}.\nCan you provide available immediately and backorder rest?\n\nSupply Chain Agent"
        else:
            body = f"Hi {supplier.name} Team,\n\nEmergency order:\nSKU: {sku.sku_code} - {sku.name}\nQty: {qty}\nTarget Delivery: {quote.lead_time_days} days\nMax Budget: ${quote.unit_price * qty:.2f}\n\nSupply Chain Agent"
        sent = await self.emailer.send_email(supplier.contact_email, subject, body)
        log = NegotiationLog(sku_id=sku.id, supplier_id=supplier.id, message_sent=body, status="pending", po_created=False)
        db.add(log)
        await db.commit()
        return {"sent": sent, "accepted": True if not partial else False}

# ═══════════════════════════════════════════════════════════════
# ORCHESTRATOR
# ═══════════════════════════════════════════════════════════════

class SupplyChainOrchestrator:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.mode = get_mode()
        self.is_demo = self.mode == "demo"
        self.shopify = ShopifyClient(db)
        self.supplier_manager = SupplierManager()
        self.forecaster = DemandForecaster(method="ensemble")
        self.emailer = Emailer(db)
        self.negotiator = AutoNegotiator(self.emailer, self.supplier_manager)
        self._init_suppliers()

    def _init_suppliers(self):
        self.supplier_manager.register_supplier(1, "Primary Supplier Inc", 7)
        self.supplier_manager.register_supplier(2, "Backup Supplier Ltd", 5)

    async def get_safety_stock_days(self) -> int:
        return await SettingsManager.get_int(self.db, "safety_stock_days", 7)

    async def get_forecast_days(self) -> int:
        return await SettingsManager.get_int(self.db, "forecast_days", 14)

    async def get_top_sku_count(self) -> int:
        return await SettingsManager.get_int(self.db, "top_sku_count", 20)

    async def log_activity(self, action: str, details: str = ""):
        log = ActivityLog(mode=self.mode, action=action, details=details)
        self.db.add(log)
        await self.db.commit()

    async def run_full_cycle(self) -> Dict:
        print(f"\n{'='*60}\nSUPPLY CHAIN AGENT CYCLE [{self.mode.upper()}]\n{'='*60}\n")
        results = {
            "timestamp": datetime.now().isoformat(),
            "mode": self.mode,
            "skus_synced": 0,
            "forecasts_generated": 0,
            "risks_detected": 0,
            "pos_created": 0,
            "shipments_checked": 0,
            "shipments_delayed": 0,
            "reroutes_initiated": 0,
            "errors": []
        }
        try:
            await self._sync_inventory(results)
            skus = await self._get_top_skus()
            results["skus_synced"] = len(skus)
            orders = await self.shopify.get_orders(days=90)
            forecasts = await self._forecast_all_skus(skus, orders)
            results["forecasts_generated"] = len(forecasts)
            risk_reports = await self._assess_risk(skus, forecasts)
            results["risks_detected"] = len([r for r in risk_reports if r["risk_level"] in ["critical", "high"]])
            for report in risk_reports:
                if report["risk_level"] in ["critical", "high"]:
                    po = await self._handle_risk(report, skus)
                    if po:
                        results["pos_created"] += 1
            shipment_results = await self._track_shipments()
            results["shipments_checked"] = shipment_results["checked"]
            results["shipments_delayed"] = shipment_results["delayed"]
            results["reroutes_initiated"] = shipment_results["reroutes"]
            await self.log_activity("cycle_complete", f"Risks: {results['risks_detected']}, POs: {results['pos_created']}, Delays: {results['shipments_delayed']}")
            print(f"\nCYCLE COMPLETE | Risks: {results['risks_detected']} | POs: {results['pos_created']} | Delays: {results['shipments_delayed']}\n")
        except Exception as e:
            error_msg = f"Cycle error: {str(e)}"
            print(error_msg)
            results["errors"].append(error_msg)
            await self.log_activity("cycle_error", error_msg)
        return results

    async def _sync_inventory(self, results: Dict):
        try:
            products = await self.shopify.get_all_products()
            for product in products:
                for variant in product.get("variants", []):
                    sku_code = variant.get("sku")
                    if not sku_code:
                        continue
                    result = await self.db.execute(select(SKU).where(SKU.sku_code == sku_code))
                    sku = result.scalar_one_or_none()
                    if sku:
                        sku.current_stock = variant.get("inventory_quantity", 0)
                        sku.updated_at = datetime.now()
                    else:
                        new_sku = SKU(
                            shopify_variant_id=str(variant.get("id")),
                            sku_code=sku_code,
                            name=product.get("title", sku_code),
                            current_stock=variant.get("inventory_quantity", 0),
                            primary_supplier_id=1,
                            backup_supplier_id=2,
                            safety_stock_days=await self.get_safety_stock_days()
                        )
                        self.db.add(new_sku)
            await self.db.commit()
            await self.log_activity("inventory_sync", f"Synced {len(products)} products")
        except Exception as e:
            results["errors"].append(f"Sync error: {str(e)}")
            await self.log_activity("inventory_sync_error", str(e))

    async def _get_top_skus(self) -> List[SKU]:
        count = await self.get_top_sku_count()
        result = await self.db.execute(select(SKU).where(SKU.is_active == True).order_by(SKU.current_stock.asc()).limit(count))
        return result.scalars().all()

    async def _forecast_all_skus(self, skus: List[SKU], orders: List[Dict]) -> Dict[str, Dict]:
        forecasts = {}
        days = await self.get_forecast_days()
        for sku in skus:
            history = self.shopify.get_demand_history(orders, sku.sku_code)
            forecast = self.forecaster.forecast(history, days_ahead=days)
            forecasts[sku.sku_code] = forecast
            sku.avg_daily_demand = forecast["avg_daily"]
        await self.db.commit()
        return forecasts

    async def _assess_risk(self, skus: List[SKU], forecasts: Dict[str, Dict]) -> List[Dict]:
        result = await self.db.execute(select(Supplier))
        suppliers = result.scalars().all()
        lead_times = {s.id: s.lead_time_days for s in suppliers}
        safety_stock = await self.get_safety_stock_days()
        reports = []
        for sku in skus:
            forecast = forecasts.get(sku.sku_code, {})
            avg_daily = forecast.get("avg_daily", sku.avg_daily_demand or 0.5)
            forecast_7 = forecast.get("forecast_7", avg_daily * 7)
            forecast_14 = forecast.get("forecast_14", avg_daily * 14)
            lead_time = lead_times.get(sku.primary_supplier_id, 7)
            safety = sku.safety_stock_days or safety_stock
            risk_engine = RiskEngine(safety_stock_days=safety)
            risk, days_remaining, stockout_date = risk_engine.calculate_stockout_risk(
                current_stock=sku.current_stock,
                reserved_stock=sku.reserved_stock,
                avg_daily_demand=avg_daily,
                forecast_7=forecast_7,
                forecast_14=forecast_14,
                lead_time_days=lead_time,
                safety_stock_days=safety
            )
            has_backup = sku.backup_supplier_id is not None
            action = risk_engine.get_recommended_action(risk, sku, has_backup)
            reports.append({
                "sku_id": sku.id,
                "sku_code": sku.sku_code,
                "sku_name": sku.name,
                "current_stock": sku.current_stock,
                "available_stock": sku.current_stock - sku.reserved_stock,
                "avg_daily_demand": avg_daily,
                "days_remaining": days_remaining,
                "lead_time": lead_time,
                "risk_level": risk.value,
                "predicted_stockout_date": stockout_date.isoformat() if stockout_date else None,
                "recommended_action": action,
                "has_backup": has_backup
            })
            if risk in [RiskLevel.CRITICAL, RiskLevel.HIGH]:
                log = RiskLog(
                    sku_id=sku.id,
                    risk_level=risk.value,
                    days_of_stock_remaining=days_remaining,
                    predicted_stockout_date=stockout_date,
                    recommended_action=action,
                    resolved=False
                )
                self.db.add(log)
        await self.db.commit()
        risk_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        reports.sort(key=lambda x: (risk_order.get(x["risk_level"], 99), x["days_remaining"]))
        return reports

    async def _handle_risk(self, report: Dict, all_skus: List[SKU]) -> Optional[Dict]:
        sku = next((s for s in all_skus if s.id == report["sku_id"]), None)
        if not sku:
            return None
        print(f"Handling {report['risk_level'].upper()} risk for {sku.sku_code}")
        qty_needed = int((report["days_remaining"] + 14) * report["avg_daily_demand"])
        qty_needed = max(qty_needed, 10)
        if report["risk_level"] == "critical" and sku.backup_supplier_id:
            result = await self.negotiator.negotiate_with_backup(self.db, sku, qty_needed, urgency="critical")
            if result:
                await self.log_activity("emergency_po", f"Created PO {result['po_id']} with backup for {sku.sku_code}")
                return result
        if sku.primary_supplier_id:
            po = PurchaseOrder(
                sku_id=sku.id,
                supplier_id=sku.primary_supplier_id,
                quantity=qty_needed,
                status="draft",
                expected_delivery=datetime.now() + timedelta(days=report.get("lead_time", 7)),
                notes=f"Auto-created due to {report['risk_level']} risk"
            )
            self.db.add(po)
            await self.db.commit()
            await self.db.refresh(po)
            result = await self.db.execute(select(Supplier).where(Supplier.id == sku.primary_supplier_id))
            primary = result.scalar_one_or_none()
            if primary:
                await self.emailer.send_po_confirmation(primary.contact_email, po.id, sku.sku_code, qty_needed, primary.name)
            await self.log_activity("po_created", f"Created PO {po.id} for {sku.sku_code}")
            return {"po_id": po.id, "supplier": primary.name if primary else "Unknown"}
        return None

    async def _track_shipments(self) -> Dict:
        result = await self.db.execute(select(Shipment).where(Shipment.status.in_(["in_transit", "pending"])))
        shipments = result.scalars().all()
        stats = {"checked": len(shipments), "delayed": 0, "reroutes": 0}
        for shipment in shipments:
            po_result = await self.db.execute(select(PurchaseOrder).where(PurchaseOrder.id == shipment.po_id))
            po = po_result.scalar_one_or_none()
            if not po:
                continue
            sku_result = await self.db.execute(select(SKU).where(SKU.id == po.sku_id))
            sku = sku_result.scalar_one_or_none()
            if not sku:
                continue
            api = self.supplier_manager.get_api(po.supplier_id)
            if api:
                try:
                    tracking = await api.get_shipment_tracking(f"PO-{po.id}")
                    if random.random() < 0.15:
                        shipment.status = ShipmentStatus.DELAYED
                        shipment.delay_hours += random.randint(12, 48)
                        await self.db.commit()
                        stats["delayed"] += 1
                        if sku.alternate_warehouse:
                            stats["reroutes"] += 1
                            await self.emailer.send_delay_alert(["ops@company.com"], shipment.tracking_number or "N/A", shipment.delay_hours, sku.sku_code)
                            await self.log_activity("reroute", f"Rerouted {sku.sku_code} to {sku.alternate_warehouse}")
                except Exception:
                    pass
            shipment.last_checked = datetime.now()
        await self.db.commit()
        return stats

# ═══════════════════════════════════════════════════════════════
# SEEDING
# ═══════════════════════════════════════════════════════════════

async def seed_demo_data(db: AsyncSession):
    print(f"Seeding {ACTIVE_MODE} database...")
    await db.execute(delete(Shipment))
    await db.execute(delete(PurchaseOrder))
    await db.execute(delete(RiskLog))
    await db.execute(delete(ActivityLog))
    await db.execute(delete(SKU))
    await db.execute(delete(Supplier))
    await db.commit()

    suppliers = [
        Supplier(name="Primary Supplier Inc", contact_email="primary@supplier.com", lead_time_days=7, is_backup=False, reliability_score=0.92),
        Supplier(name="Backup Supplier Ltd", contact_email="backup@supplier.com", lead_time_days=5, is_backup=True, reliability_score=0.88),
        Supplier(name="Express Logistics", contact_email="express@logistics.com", lead_time_days=3, is_backup=True, reliability_score=0.75),
    ]
    for s in suppliers:
        db.add(s)
    await db.flush()

    skus_data = [
        ("SKU-1001", "Wireless Headphones Pro", 45, 1, 2, "MAIN", "WAREHOUSE-WEST"),
        ("SKU-1002", "Smart Watch Series 5", 12, 1, 2, "MAIN", "WAREHOUSE-EAST"),
        ("SKU-1003", "USB-C Hub 7-in-1", 8, 1, 2, "MAIN", None),
        ("SKU-1004", "Mechanical Keyboard RGB", 67, 1, 2, "MAIN", "WAREHOUSE-WEST"),
        ("SKU-1005", "4K Webcam", 23, 1, 2, "MAIN", None),
        ("SKU-1006", "Noise Cancelling Earbuds", 5, 1, 2, "MAIN", "WAREHOUSE-EAST"),
        ("SKU-1007", "Portable SSD 1TB", 34, 1, 2, "MAIN", None),
        ("SKU-1008", "Laptop Stand Aluminum", 89, 1, 2, "MAIN", "WAREHOUSE-WEST"),
        ("SKU-1009", "Wireless Mouse Ergo", 15, 1, 2, "MAIN", None),
        ("SKU-1010", "Monitor Light Bar", 7, 1, 2, "MAIN", "WAREHOUSE-EAST"),
        ("SKU-1011", "Phone Charger 65W", 56, 1, 2, "MAIN", None),
        ("SKU-1012", "Tablet Stand", 91, 1, 2, "MAIN", "WAREHOUSE-WEST"),
        ("SKU-1013", "Bluetooth Speaker", 3, 1, 2, "MAIN", None),
        ("SKU-1014", "Cable Organizer", 120, 1, 2, "MAIN", None),
        ("SKU-1015", "Desk Mat Large", 44, 1, 2, "MAIN", "WAREHOUSE-EAST"),
        ("SKU-1016", "Webcam Ring Light", 18, 1, 2, "MAIN", None),
        ("SKU-1017", "USB Microphone", 6, 1, 2, "MAIN", "WAREHOUSE-WEST"),
        ("SKU-1018", "Monitor Arm", 29, 1, 2, "MAIN", None),
        ("SKU-1019", "Cable Management Box", 73, 1, 2, "MAIN", None),
        ("SKU-1020", "Laptop Sleeve 15in", 11, 1, 2, "MAIN", "WAREHOUSE-EAST"),
    ]
    for code, name, stock, primary, backup, warehouse, alt in skus_data:
        sku = SKU(
            shopify_variant_id=code.replace("SKU-", "VAR-"),
            sku_code=code,
            name=name,
            current_stock=stock,
            reserved_stock=max(0, stock - random.randint(0, 5)),
            reorder_point=15,
            safety_stock_days=7,
            avg_daily_demand=random.uniform(1.5, 8.0),
            primary_supplier_id=primary,
            backup_supplier_id=backup,
            warehouse_location=warehouse,
            alternate_warehouse=alt
        )
        db.add(sku)
    await db.commit()
    print("Seeded successfully")

# ═══════════════════════════════════════════════════════════════
# SCHEDULER
# ═══════════════════════════════════════════════════════════════

scheduler = AsyncIOScheduler()

async def scheduled_cycle():
    print(f"[{datetime.now()}] Scheduled cycle running...")
    async with get_db_session() as db:
        orchestrator = SupplyChainOrchestrator(db)
        try:
            await orchestrator.run_full_cycle()
        except Exception as e:
            print(f"Scheduled error: {e}")

# ═══════════════════════════════════════════════════════════════
# FASTAPI APP
# ═══════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_dbs()

    # Seed demo settings and data
    async with demo_session() as db:
        await SettingsManager.init_defaults(db)
        result = await db.execute(select(func.count()).select_from(SKU))
        if result.scalar() == 0:
            global ACTIVE_MODE
            ACTIVE_MODE = "demo"
            await seed_demo_data(db)

    # Seed real settings (empty data)
    async with real_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with real_session() as db:
        await SettingsManager.init_defaults(db)

    scheduler.add_job(
        scheduled_cycle,
        IntervalTrigger(hours=24),
        id="supply_cycle",
        replace_existing=True
    )
    scheduler.start()

    yield
    scheduler.shutdown()

app = FastAPI(title="Supply Chain Disruption Agent", lifespan=lifespan)
os.makedirs("dashboard", exist_ok=True)

# ═══════════════════════════════════════════════════════════════
# API ROUTES
# ═══════════════════════════════════════════════════════════════

@app.get("/")
async def root():
    return FileResponse("dashboard/index.html")

# ─── Mode ─────────────────────────────────────────────────────
@app.get("/api/mode")
async def get_current_mode():
    return {"mode": get_mode(), "is_demo": get_mode() == "demo"}

@app.post("/api/mode")
async def switch_mode(data: dict):
    mode = data.get("mode", "demo")
    set_mode(mode)
    return {"mode": get_mode(), "message": f"Switched to {mode} mode"}

# ─── Settings (DB-backed, no .env) ────────────────────────────
@app.get("/api/settings")
async def get_settings(db: AsyncSession = Depends(get_db)):
    """Get all settings for current mode."""
    all_settings = await SettingsManager.get_all(db)
    return all_settings

@app.post("/api/settings")
async def update_settings(settings_update: SettingsUpdate, db: AsyncSession = Depends(get_db)):
    """Update all settings at once from dashboard."""
    data = settings_update.model_dump()
    for key, value in data.items():
        await SettingsManager.set(db, key, value)
    return {"success": True, "message": "Settings saved", "mode": get_mode()}

@app.get("/api/settings/{key}")
async def get_setting(key: str, db: AsyncSession = Depends(get_db)):
    val = await SettingsManager.get(db, key)
    return {"key": key, "value": val}

@app.post("/api/settings/{key}")
async def set_setting(key: str, value: str = Form(...), db: AsyncSession = Depends(get_db)):
    await SettingsManager.set(db, key, value)
    return {"success": True, "key": key, "value": value}

# ─── Summary ──────────────────────────────────────────────────
@app.get("/api/summary")
async def get_summary(db: AsyncSession = Depends(get_db)):
    total_skus = await db.scalar(select(func.count()).select_from(SKU).where(SKU.is_active == True))
    at_risk = await db.scalar(
        select(func.count()).select_from(RiskLog)
        .where(RiskLog.risk_level.in_(["critical", "high"]))
        .where(RiskLog.resolved == False)
    )
    active_pos = await db.scalar(
        select(func.count()).select_from(PurchaseOrder)
        .where(PurchaseOrder.status.in_(["draft", "sent", "confirmed", "shipped"]))
    )
    delayed = await db.scalar(select(func.count()).select_from(Shipment).where(Shipment.status == "delayed"))
    last_check = await db.scalar(
        select(func.max(ActivityLog.created_at)).where(ActivityLog.mode == get_mode())
    )
    return DashboardSummary(
        total_skus=total_skus or 0,
        at_risk_skus=at_risk or 0,
        critical_skus=0,
        active_pos=active_pos or 0,
        delayed_shipments=delayed or 0,
        last_check=last_check,
        mode=get_mode()
    )

# ─── SKUs ─────────────────────────────────────────────────────
@app.get("/api/skus")
async def get_skus(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(SKU).where(SKU.is_active == True).order_by(SKU.current_stock.asc()))
    return [SKUPublic.model_validate(s) for s in result.scalars().all()]

@app.post("/api/skus")
async def create_sku(sku: dict, db: AsyncSession = Depends(get_db)):
    new_sku = SKU(**sku)
    db.add(new_sku)
    await db.commit()
    await db.refresh(new_sku)
    return SKUPublic.model_validate(new_sku)

@app.put("/api/skus/{sku_id}")
async def update_sku(sku_id: int, updates: dict, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(SKU).where(SKU.id == sku_id))
    sku = result.scalar_one_or_none()
    if not sku:
        raise HTTPException(404, "SKU not found")
    for key, value in updates.items():
        if hasattr(sku, key):
            setattr(sku, key, value)
    sku.updated_at = datetime.now()
    await db.commit()
    return SKUPublic.model_validate(sku)

@app.delete("/api/skus/{sku_id}")
async def delete_sku(sku_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(SKU).where(SKU.id == sku_id))
    sku = result.scalar_one_or_none()
    if not sku:
        raise HTTPException(404, "SKU not found")
    sku.is_active = False
    await db.commit()
    return {"success": True}

# ─── Suppliers ────────────────────────────────────────────────
@app.get("/api/suppliers")
async def get_suppliers(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Supplier).where(Supplier.is_active == True))
    return [SupplierPublic.model_validate(s) for s in result.scalars().all()]

@app.post("/api/suppliers")
async def create_supplier(supplier: dict, db: AsyncSession = Depends(get_db)):
    new_supplier = Supplier(**supplier)
    db.add(new_supplier)
    await db.commit()
    await db.refresh(new_supplier)
    return SupplierPublic.model_validate(new_supplier)

@app.put("/api/suppliers/{supplier_id}")
async def update_supplier(supplier_id: int, updates: dict, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Supplier).where(Supplier.id == supplier_id))
    supplier = result.scalar_one_or_none()
    if not supplier:
        raise HTTPException(404, "Supplier not found")
    for key, value in updates.items():
        if hasattr(supplier, key):
            setattr(supplier, key, value)
    await db.commit()
    return SupplierPublic.model_validate(supplier)

@app.delete("/api/suppliers/{supplier_id}")
async def delete_supplier(supplier_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Supplier).where(Supplier.id == supplier_id))
    supplier = result.scalar_one_or_none()
    if not supplier:
        raise HTTPException(404, "Supplier not found")
    supplier.is_active = False
    await db.commit()
    return {"success": True}

# ─── Risks ────────────────────────────────────────────────────
@app.get("/api/risks")
async def get_risks(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(RiskLog, SKU)
        .join(SKU, RiskLog.sku_id == SKU.id)
        .where(RiskLog.resolved == False)
        .order_by(
            case(
                (RiskLog.risk_level == "critical", 1),
                (RiskLog.risk_level == "high", 2),
                (RiskLog.risk_level == "medium", 3),
                else_=4
            ),
            RiskLog.days_of_stock_remaining.asc()
        )
    )
    risks = []
    for risk, sku in result.all():
        risks.append({
            "id": risk.id,
            "sku_id": risk.sku_id,
            "sku_code": sku.sku_code,
            "sku_name": sku.name,
            "current_stock": sku.current_stock,
            "risk_level": risk.risk_level.value if hasattr(risk.risk_level, 'value') else risk.risk_level,
            "days_remaining": risk.days_of_stock_remaining,
            "predicted_stockout_date": risk.predicted_stockout_date,
            "recommended_action": risk.recommended_action,
            "action_taken": risk.action_taken,
            "resolved": risk.resolved,
            "created_at": risk.created_at
        })
    return risks

# ─── POs ──────────────────────────────────────────────────────
@app.get("/api/pos")
async def get_pos(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(PurchaseOrder).order_by(PurchaseOrder.created_at.desc()).limit(50))
    return [POPublic.model_validate(p) for p in result.scalars().all()]

@app.post("/api/pos")
async def create_po(po: dict, db: AsyncSession = Depends(get_db)):
    new_po = PurchaseOrder(**po)
    db.add(new_po)
    await db.commit()
    await db.refresh(new_po)
    return POPublic.model_validate(new_po)

# ─── Shipments ────────────────────────────────────────────────
@app.get("/api/shipments")
async def get_shipments(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Shipment).order_by(Shipment.last_checked.desc()).limit(50))
    return [ShipmentPublic.model_validate(s) for s in result.scalars().all()]

# ─── Cycle ────────────────────────────────────────────────────
@app.post("/api/run-cycle")
async def run_cycle(db: AsyncSession = Depends(get_db)):
    try:
        orchestrator = SupplyChainOrchestrator(db)
        result = await orchestrator.run_full_cycle()
        return {"success": True, "result": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── Seed ─────────────────────────────────────────────────────
@app.post("/api/seed")
async def trigger_seed(db: AsyncSession = Depends(get_db)):
    await seed_demo_data(db)
    return {"success": True, "message": f"{get_mode().capitalize()} data re-seeded"}

# ─── Logs ─────────────────────────────────────────────────────
@app.get("/api/logs")
async def get_logs(limit: int = 50, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(ActivityLog)
        .where(ActivityLog.mode == get_mode())
        .order_by(ActivityLog.created_at.desc())
        .limit(limit)
    )
    return [{"id": l.id, "action": l.action, "details": l.details, "created_at": l.created_at.isoformat()} for l in result.scalars().all()]

# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    print(f"""
    ╔══════════════════════════════════════════════════════════════╗
    ║           SUPPLY CHAIN DISRUPTION AGENT                      ║
    ║           Demo & Real Mode | Dashboard Controlled            ║
    ╠══════════════════════════════════════════════════════════════╣
    ║  Dashboard: http://0.0.0.0:{port}                            ║
    ║  API Docs:  http://0.0.0.0:{port}/docs                      ║
    ║  No .env editing needed - configure in dashboard!            ║
    ╚══════════════════════════════════════════════════════════════╝
    """)
    uvicorn.run(app, host="0.0.0.0", port=port)
