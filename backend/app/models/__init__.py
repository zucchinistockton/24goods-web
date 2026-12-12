"""SQLAlchemy 2 typed models. Schema DDL lives in ``migrations/`` (hand-written SQL)."""

from app.models.base import Base
from app.models.catalog import Category, Product, ProductVariant
from app.models.chat import (
    Attachment,
    Conversation,
    ConversationPin,
    CsReplyTemplate,
    Message,
    Quote,
)
from app.models.content import AfterSales, AnnouncementRead, Article
from app.models.downloads import DownloadFile, DownloadVersion
from app.models.growth import (
    ApiToken,
    BlockedIP,
    PromoCode,
    PromoRedemption,
    Reseller,
    ResellerDomain,
    ResellerPayout,
    ResellerPrice,
    TenantSecret,
)
from app.models.inventory import CardBatch, CardStock, Delivery
from app.models.ledger import LedgerEntry
from app.models.orders import Checkout, Order, OrderEvent, Payment
from app.models.payment_config import LegacyPayUrl, PaymentAttempt, PaymentGateway, PaymentTest
from app.models.procurement import (
    HalfPriceCheck,
    ProcurementCredential,
    ProcurementFunding,
    ProcurementJob,
    RedeemAttempt,
    SupplierAccount,
    SupplierLedgerEntry,
    SupplierOffer,
    SupplierWebhookEvent,
    SupportSession,
)
from app.models.sms import SmsAttempt, SmsProduct, SmsSession
from app.models.system import AuditLog, Outbox
from app.models.tenancy import CustomDomain, Tenant
from app.models.users import AgentStatus, User, UserTotp

__all__ = [
    "AfterSales",
    "AgentStatus",
    "AnnouncementRead",
    "ApiToken",
    "Article",
    "Attachment",
    "AuditLog",
    "Base",
    "BlockedIP",
    "CardBatch",
    "CardStock",
    "Category",
    "Checkout",
    "Conversation",
    "ConversationPin",
    "CsReplyTemplate",
    "CustomDomain",
    "Delivery",
    "DownloadFile",
    "DownloadVersion",
    "HalfPriceCheck",
    "LedgerEntry",
    "LegacyPayUrl",
    "Message",
    "OperationEvent",
    "Order",
    "OrderEvent",
    "Outbox",
    "Payment",
    "PaymentAttempt",
    "PaymentGateway",
    "PaymentTest",
    "ProcurementCredential",
    "ProcurementFunding",
    "ProcurementJob",
    "Product",
    "ProductVariant",
    "PromoCode",
    "PromoRedemption",
    "Quote",
    "RedeemAttempt",
    "Reseller",
    "ResellerDomain",
    "ResellerPayout",
    "ResellerPrice",
    "ServiceEntitlement",
    "ServiceReminder",
    "ServiceRenewal",
    "SmsAttempt",
    "SmsProduct",
    "SmsSession",
    "SupplierAccount",
    "SupplierLedgerEntry",
    "SupplierOffer",
    "SupplierWebhookEvent",
    "SupportSession",
    "Tenant",
    "TenantSecret",
    "User",
    "UserTotp",
]

from app.models.operations import (
    OperationEvent,
    ServiceEntitlement,
    ServiceReminder,
    ServiceRenewal,
)
