"""Batch merchant categorization via Groq (single API call)."""
import json
import logging
from openai import OpenAI
from app.core.database import settings
from app.models.transaction import CategoryEnum

logger = logging.getLogger(__name__)

_groq_client = OpenAI(
    api_key=settings.groq_api_key,
    base_url="https://api.groq.com/openai/v1",
)

_VALID_CATEGORIES = {c.value for c in CategoryEnum}

_SYSTEM_PROMPT = """You are a transaction categorizer for Indian UPI/Google Pay transactions.
You will receive a JSON array of merchant names.
For each merchant name, return exactly one category.
Allowed categories (use ONLY these exact strings):
- food
- shopping
- grocery
- recharge
- travel
- bills
- transfer
- salary
- medical
- fuel
- others

Category rules:
- food: restaurants, Swiggy, Zomato, cafes, food delivery, bakeries, dining
- shopping: Amazon, Flipkart, Myntra, Meesho, Nykaa, retail stores, e-commerce
- recharge: Airtel, Jio, BSNL, Vi, DTH recharge, mobile top-up, broadband
- travel: Uber, Ola, Rapido, IRCTC, MakeMyTrip, auto, cab, bus, metro, BMTC
- transfer: person-to-person UPI, split bills, personal names (e.g. "Rekha Sharma")
- bills: electricity, BESCOM, MSEB, gas, water, EMI, loan repayment, insurance
- salary: Salary, Salary Credit, Payroll, Employer Payment
- medical: Medical Store, Pharmacy, Apollo Pharmacy
- fuel: Fuel, Petrol Pump, Indian Oil, HP, BPCL, Bharat Petroleum
- grocery:kirana, grocery, supermarket, mart, fresh, dairy, milk, provision, general store, fruits, vegetables
- others: everything that doesn't fit the above

IMPORTANT:
1. Return ONLY a valid JSON array.
2. Do Not return a JSON object.
3. Do Not return Python code.
4. Do Not return Markdown.
5. Do NOT return triple backticks.
6. Do NOT explain anything.
7. The output array length MUST exactly equal the input array length.
8. The first output corresponds to the first merchant, the second output corresponds to the second merchant, and so on.

Example Input:
["Amazon", "Salary", "Swiggy", "Fuel"]

Example Output:
["shopping", "salary", "food", "fuel"]

"""


def categorize_merchants(merchant_names: list[str]) -> list[str]:
    """Return a category string for each merchant name (batch Groq call)."""
    if not merchant_names:
        return []
    user_content = json.dumps(merchant_names)


    try:
        response = _groq_client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            temperature=0.0,
            max_tokens=512,
        )
        raw = response.choices[0].message.content.strip()
        # Extract JSON array even if wrapped in markdown code fences
        json_match = raw
        if "```" in raw:
            import re
            m = re.search(r"\[.*?\]", raw, re.DOTALL)
            json_match = m.group(0) if m else "[]"

        categories: list = json.loads(json_match)
        if not isinstance(categories, list) or len(categories) != len(merchant_names):
            raise ValueError("Unexpected response shape")
        return [
            c.lower() if c.lower() in _VALID_CATEGORIES else "others"
            for c in categories
        ]
    
    except Exception as e:
        logger.warning("Groq categorization failed: %s — falling back to 'others'", e)
        return ["others"] * len(merchant_names)