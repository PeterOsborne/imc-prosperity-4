from datamodel import OrderDepth, TradingState, Order, ProsperityEncoder
from typing import Dict, List, Any, Optional
import json
import math


# ── Logger ───────────────────────────────────────────────────────────────────
class Logger:
    def __init__(self) -> None:
        self.logs = ""

    def print(self, *args: Any, sep=" ", end="\n") -> None:
        self.logs += sep.join(map(str, args)) + end

    def flush(self, state: TradingState, orders: Dict[str, List[Order]], conversions: int, trader_data: str) -> None:
        print(json.dumps({
            "state": state,
            "orders": orders,
            "conversions": conversions,
            "traderData": trader_data,
            "logs": self.logs,
        }, cls=ProsperityEncoder, separators=(",", ":")))
        self.logs = ""

logger = Logger()


# ── Shared primitives ─────────────────────────────────────────────────────────
def take_orders(
    product: str,
    order_depth: OrderDepth,
    fair_value: float,
    position: int,
    limit: int,
) -> tuple[List[Order], int]:
    orders: List[Order] = []

    for ask_price in sorted(order_depth.sell_orders.keys()):
        ask_vol = -order_depth.sell_orders[ask_price]
        if ask_price < fair_value:
            buy_qty = min(ask_vol, limit - position)
            if buy_qty <= 0:
                break
            orders.append(Order(product, ask_price, buy_qty))
            position += buy_qty
            logger.print(f"  TAKE BUY  {buy_qty}x @ {ask_price}")
        elif ask_price == math.ceil(fair_value) and position < 0:
            buy_qty = min(ask_vol, min(limit - position, -position))
            if buy_qty > 0:
                orders.append(Order(product, ask_price, buy_qty))
                position += buy_qty
                logger.print(f"  TAKE BUY(flat) {buy_qty}x @ {ask_price}")
        else:
            break

    for bid_price in sorted(order_depth.buy_orders.keys(), reverse=True):
        bid_vol = order_depth.buy_orders[bid_price]
        if bid_price > fair_value:
            sell_qty = min(bid_vol, limit + position)
            if sell_qty <= 0:
                break
            orders.append(Order(product, bid_price, -sell_qty))
            position -= sell_qty
            logger.print(f"  TAKE SELL {sell_qty}x @ {bid_price}")
        elif bid_price == math.floor(fair_value) and position > 0:
            sell_qty = min(bid_vol, min(limit + position, position))
            if sell_qty > 0:
                orders.append(Order(product, bid_price, -sell_qty))
                position -= sell_qty
                logger.print(f"  TAKE SELL(flat) {sell_qty}x @ {bid_price}")
        else:
            break

    return orders, position


def make_orders(
    product: str,
    order_depth: OrderDepth,
    position: int,
    limit: int,
) -> tuple[List[Order], int]:
    orders: List[Order] = []

    if not order_depth.buy_orders or not order_depth.sell_orders:
        return orders, position

    best_bid = max(order_depth.buy_orders.keys())
    best_ask = min(order_depth.sell_orders.keys())

    our_bid = best_bid + 1
    our_ask = best_ask - 1

    if our_bid >= our_ask:
        return orders, position

    buy_cap = limit - position
    sell_cap = limit + position

    if buy_cap > 0:
        orders.append(Order(product, our_bid, buy_cap))
        logger.print(f"  MAKE BUY  {buy_cap}x @ {our_bid}")

    if sell_cap > 0:
        orders.append(Order(product, our_ask, -sell_cap))
        logger.print(f"  MAKE SELL {sell_cap}x @ {our_ask}")

    return orders, position


# ── Per-product strategies ────────────────────────────────────────────────────
EMERALDS_LIMIT = 80
EMERALDS_FAIR  = 10_000
TOMATOES_LIMIT = 80

def emeralds(order_depth: OrderDepth, position: int) -> List[Order]:
    """Stable product — constant fair value."""
    orders, position = take_orders("EMERALDS", order_depth, EMERALDS_FAIR, position, EMERALDS_LIMIT)
    make, position   = make_orders("EMERALDS", order_depth, position, EMERALDS_LIMIT)
    return orders + make

def tomatoes(order_depth: OrderDepth, position: int, data: dict) -> List[Order]:
    """Trending product — MM mid from first level with volume >= 15, fallback to t-1."""
    bids = sorted(order_depth.buy_orders.items(), reverse=True)
    asks = sorted(order_depth.sell_orders.items())

    bid_mm = next((p for p, v in bids if v >= 15), None)
    ask_mm = next((p for p, v in asks if -v >= 15), None)

    if bid_mm is not None and ask_mm is not None:
        fair = (bid_mm + ask_mm) / 2
        data["tomatoes_last_fair"] = fair
    else:
        fair = data.get("tomatoes_last_fair")
        if fair is None:
            return []
        logger.print(f"  TOMATOES MM absent, using last fair={fair}")

    logger.print(f"  TOMATOES fair={fair}")
    orders, position = take_orders("TOMATOES", order_depth, fair, position, TOMATOES_LIMIT)
    make, position   = make_orders("TOMATOES", order_depth, position, TOMATOES_LIMIT)
    return orders + make


# ── Trader ────────────────────────────────────────────────────────────────────
class Trader:

    def bid(self) -> int:
        return 15

    def run(self, state: TradingState):
        data: dict = {}
        if state.traderData:
            try:
                data = json.loads(state.traderData)
            except Exception:
                pass

        result: Dict[str, List[Order]] = {}

        for product, order_depth in state.order_depths.items():
            position = state.position.get(product, 0)
            logger.print(f"[{state.timestamp}] {product} pos={position}")

            if product == "EMERALDS":
                result[product] = emeralds(order_depth, position)
            elif product == "TOMATOES":
                result[product] = tomatoes(order_depth, position, data)

        new_trader_data = json.dumps(data)
        logger.flush(state, result, conversions := 0, new_trader_data)
        return result, conversions, new_trader_data