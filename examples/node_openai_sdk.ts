// npm i openai && BUDGET_ROUTER_KEY=<router key> npx tsx examples/node_openai_sdk.ts
import OpenAI from "openai";

const client = new OpenAI({
  baseURL: process.env.BUDGET_ROUTER_URL ?? "http://localhost:8080/v1",
  apiKey: process.env.BUDGET_ROUTER_KEY!,
});

const { data, response } = await client.chat.completions
  .create({
    model: "budget-router",
    messages: [{ role: "user", content: "Give me three names for a pet hedgehog, comma separated." }],
  })
  .withResponse();

console.log("route:", response.headers.get("x-router-route"), "saved:", response.headers.get("x-router-saved-usd"));
console.log(data.choices[0].message.content);
