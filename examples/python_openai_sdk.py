"""Point the official OpenAI SDK at Budget Router: change base_url, use a router key.

    pip install openai
    BUDGET_ROUTER_URL=http://localhost:8080/v1 BUDGET_ROUTER_KEY=<router key> python examples/python_openai_sdk.py
"""

import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ.get("BUDGET_ROUTER_URL", "http://localhost:8080/v1"),
    api_key=os.environ["BUDGET_ROUTER_KEY"],
)

TEXT = (
    "A reverse proxy is a server that sits in front of one or more backend servers and forwards "
    "client requests to them. It can add TLS termination, caching, load balancing and access "
    "control without the backends needing to know about it."
)

r = client.chat.completions.with_raw_response.create(
    model="budget-router",
    messages=[{"role": "user", "content": f"Summarize in one sentence: {TEXT}"}],
)
print("route:", r.headers.get("x-router-route"), "| check:", r.headers.get("x-router-check"))
print("cost:", r.headers.get("x-router-cost-usd"), "| would have paid:", r.headers.get("x-router-counterfactual-usd"),
      "| saved:", r.headers.get("x-router-saved-usd"))
print(r.parse().choices[0].message.content)
