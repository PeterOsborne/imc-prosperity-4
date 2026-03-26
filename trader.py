from datamodel import OrderDepth, UserId, TradingState, Order, ProsperityEncoder
from typing import Dict, List, Any
import json

# ─────────────────────────────────────────────────────────────────────────────
# Logger — keeps stdout within IMC's size limit for the log viewer
# ─────────────────────────────────────────────────────────────────────────────
class Logger:
    def __init__(self) -> None:
        self.logs = ""

    def print(self, *args: Any, sep: str = " ", end: str = "\n") -> None:
        self.logs += sep.join(map(str, args)) + end

    def flush(self, state: TradingState, orders: Dict[str, List[Order]],
              conversions: int, trader_data: str) -> None:
        print(json.dumps({
            "state": state,
            "orders": orders,
            "conversions": conversions,
            "traderData": trader_data,
            "logs": self.logs,
        }, cls=ProsperityEncoder, separators=(",", ":")))
        self.logs = ""

logger = Logger()

# ─────────────────────────────────────────────────────────────────────────────
# Per-product position limits — update each round as new products are revealed
# ─────────────────────────────────────────────────────────────────────────────
POSITION_LIMITS: Dict[str, int] = {
    # Round 1 products (update once disclosed):
    # "PRODUCT_NAME": 50,
}

# ─────────────────────────────────────────────────────────────────────────────
# Trader
# ─────────────────────────────────────────────────────────────────────────────
class Trader:

    # Required for Algo Round 2 only; harmless to include in all rounds.
    def bid(self) -> int:
        return 15

    def run(self, state: TradingState):
        # ── 1. Restore persistent state ──────────────────────────────────────
        data: dict = {}
        if state.traderData:
            try:
                data = json.loads(state.traderData)
            except Exception:
                pass

        # ── 2. Build orders ───────────────────────────────────────────────────
        result: Dict[str, List[Order]] = {}

        for product, order_depth in state.order_depths.items():
            position  = state.position.get(product, 0)
            limit     = POSITION_LIMITS.get(product, 20)  # fallback 20 if not set
            orders: List[Order] = []

            # --- Estimate fair value (replace with real logic per product) ---
            fair_value = self.fair_value(product, order_depth, data)
            if fair_value is None:
                result[product] = []
                continue

            logger.print(f"[{state.timestamp}] {product} | pos={position} | fv={fair_value:.1f}")

            # --- Take mispriced orders aggressively --------------------------
            # Buy any asks below fair value
            for ask_price in sorted(order_depth.sell_orders.keys()):
                if ask_price >= fair_value:
                    break
                ask_vol   = -order_depth.sell_orders[ask_price]  # make positive
                buy_cap   = limit - position
                buy_qty   = min(ask_vol, buy_cap)
                if buy_qty <= 0:
                    break
                orders.append(Order(product, ask_price, buy_qty))
                position += buy_qty
                logger.print(f"  TAKE BUY  {buy_qty}x @ {ask_price}")

            # Sell into any bids above fair value
            for bid_price in sorted(order_depth.buy_orders.keys(), reverse=True):
                if bid_price <= fair_value:
                    break
                bid_vol   = order_depth.buy_orders[bid_price]
                sell_cap  = limit + position
                sell_qty  = min(bid_vol, sell_cap)
                if sell_qty <= 0:
                    break
                orders.append(Order(product, bid_price, -sell_qty))
                position -= sell_qty
                logger.print(f"  TAKE SELL {sell_qty}x @ {bid_price}")

            # --- Post passive quotes around fair value (market making) -------
            spread    = 2   # ticks either side — tune per product
            buy_cap   = limit - position
            sell_cap  = limit + position

            if buy_cap > 0:
                orders.append(Order(product, int(fair_value) - spread, buy_cap))
                logger.print(f"  MAKE BUY  {buy_cap}x @ {int(fair_value) - spread}")
            if sell_cap > 0:
                orders.append(Order(product, int(fair_value) + spread, -sell_cap))
                logger.print(f"  MAKE SELL {sell_cap}x @ {int(fair_value) + spread}")

            result[product] = orders

        # ── 3. Conversions (0 = no conversion request this iteration) ────────
        conversions = 0

        # ── 4. Serialise state (max 50_000 chars — keep it lean!) ─────────────
        new_trader_data = json.dumps(data)

        logger.flush(state, result, conversions, new_trader_data)
        return result, conversions, new_trader_data

    # ─────────────────────────────────────────────────────────────────────────
    # Fair value estimation — the main thing you need to customise
    # ─────────────────────────────────────────────────────────────────────────
    def fair_value(self, product: str, order_depth: OrderDepth, data: dict):
        """
        Return an estimated fair value for the product.

        Strategies to implement here based on product type:
          - Stable/mean-reverting (e.g. Rainforest Resin / Emeralds in P3):
                return KNOWN_FAIR_VALUE  # hardcode once you confirm from data

          - Trending (e.g. Kelp):
                alpha = 0.1
                mid = self.mid_price(order_depth)
                ema = data.get(product, {}).get("ema", mid)
                ema = alpha * mid + (1 - alpha) * ema
                data.setdefault(product, {})["ema"] = ema
                return ema

          - ETF / basket:
                Derive from sum of component fair values

          - Cross-exchange arbitrage:
                Use state.observations.conversionObservations[product]
                implied_bid = obs.bidPrice - obs.exportTariff - obs.transportFees
                implied_ask = obs.askPrice + obs.importTariff + obs.transportFees
        """
        return self.mid_price(order_depth)

    def mid_price(self, order_depth: OrderDepth):
        """Simple best-bid/best-ask midpoint."""
        if not order_depth.buy_orders or not order_depth.sell_orders:
            return None
        best_bid = max(order_depth.buy_orders.keys())
        best_ask = min(order_depth.sell_orders.keys())
        return (best_bid + best_ask) / 2