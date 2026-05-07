from pydantic import BaseModel


class SummaryResponse(BaseModel):
    total_spent: int
    total_received: int
    transaction_count: int
    avg_per_day: int
    top_category: str
    top_merchant: str


class CategoryAmount(BaseModel):
    category: str
    amount: int


class MonthlyTrend(BaseModel):
    month: str
    value: int


class TopMerchant(BaseModel):
    name: str
    logo: str
    color: str
    amount: int
    txns: int


class SpendingHeatmap(BaseModel):
    heatmap: list[int]
