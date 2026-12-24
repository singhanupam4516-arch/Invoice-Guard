"""Shapes the LLM must fill in. Field descriptions are part of the prompt."""
from typing import Literal

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    item_code: str = Field(description="Item or part code exactly as printed")
    description: str
    qty: float
    rate: float = Field(description="Price per unit before tax")
    gst_rate: float = Field(description="GST percentage for this line, for example 18")
    amount: float = Field(description="Line amount before tax, as printed")


class Invoice(BaseModel):
    invoice_number: str
    invoice_date: str = Field(description="Invoice date as YYYY-MM-DD. Indian documents print day before month")
    vendor_name: str = Field(description="The seller who issued the invoice, not the buyer")
    vendor_gstin: str = Field(description="15-character GSTIN of the seller")
    po_number: str = Field(description="Purchase order number, or an empty string if none is printed")
    lines: list[LineItem]
    subtotal: float = Field(description="Total before tax, as printed")
    cgst: float = Field(description="CGST amount as printed, or 0")
    sgst: float = Field(description="SGST amount as printed, or 0")
    igst: float = Field(description="IGST amount as printed, or 0")
    total: float = Field(description="Grand total as printed")


class Proposal(BaseModel):
    action: Literal["pay", "hold", "reject"]
    summary: str = Field(description="One sentence a finance manager can act on")
    reasoning: str = Field(description="Two to four sentences linking the evidence to the action")
    evidence_ids: list[str] = Field(description="IDs of the evidence that supports the action, for example E1")


class VendorEmail(BaseModel):
    subject: str
    body: str
