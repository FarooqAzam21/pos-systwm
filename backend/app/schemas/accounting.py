from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.accounting import AccountType


class AccountCreate(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=160)
    account_type: AccountType
    parent_id: UUID | None = None
    description: str | None = Field(default=None, max_length=500)
    is_active: bool = True


class AccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    parent_id: UUID | None = None
    description: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class AccountMappingUpdate(BaseModel):
    account_id: UUID


class PeriodCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    starts_on: date
    ends_on: date


class JournalLineInput(BaseModel):
    account_id: UUID
    debit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    credit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    description: str | None = Field(default=None, max_length=300)
    party_type: str | None = Field(default=None, pattern="^(customer|supplier)$")
    party_id: UUID | None = None
    branch_id: UUID | None = None


class JournalCreate(BaseModel):
    reference: str | None = Field(default=None, max_length=40)
    transaction_date: date
    description: str = Field(min_length=1, max_length=500)
    journal_type: str = Field(default="general", pattern="^(sales|purchase|cash|bank|general|opening)$")
    source_type: str | None = Field(default=None, max_length=40)
    source_id: str | None = Field(default=None, max_length=100)
    lines: list[JournalLineInput] = Field(min_length=2)


class OpeningBalanceCreate(BaseModel):
    transaction_date: date
    lines: list[JournalLineInput] = Field(min_length=2)
