# Rebound Sniper v2 — Pump.fun 6H Paper Sprint (Dec 21)
# hello — bot paper-trading untuk harness pumpfun-replay/v2.
#
# Strategi: beli koin yang baru jatuh (dip) tapi sudah dibeli kembali
# oleh banyak dompet berbeda, lalu keluar dengan stop + trailing stop
# + take-profit; pemenang besar dibiarkan lari (rider).
# Deterministik: semua uang int (lamports), harga dibanding sebagai
# pecahan vq/vt tanpa float, tanpa jam, tanpa random, tanpa env — dua
# eksekusi grader menghasilkan action log byte-identik.
#
# Aturan pasar (dari kit): modal paper 10 SOL, maks 5 posisi terbuka,
# maks 16 order per batch, latensi 2 slot, fee protokol 95 bps +
# kreator 30 bps, base 5.000 + priority 100.000 lamports per order.
# Guardrail: minimal 20 round trip koin berbeda (>= 0,01 SOL),
# max drawdown <= 50%, PnL > 0 syarat hadiah.
#
# Entry (dip-rebound): harga sekarang <= (100-DUMP_PCT)% harga
# DUMP_WIN slot lalu DAN >= BUYERS_MIN pembeli berbeda dengan net flow
# positif dalam RET_WIN slot terakhir, umur >= AGE_MIN slot,
# cadangan riil >= RQ_MIN, ukuran SIZE per koin (sekali beli).
# Exit: stop bila proceeds <= STOP_PCT% biaya; trailing bila proceeds
# <= TRAIL_PCT% puncak proceeds; take-profit bila proceeds >= TP_PCT%
# biaya; tahan maks HOLD slot. Rider: bila cadangan riil >= RIDER_RQ
# dan posisi untung, trail lebar RIDER_TRAIL_PCT% dan tahan RIDER_HOLD.
# Probe guardrail: bila round trip tertinggal setelah PROBE_AFTER slot
# sejak batch pertama, beli tiket kecil pada koin cadangan riil
# terbesar yang belum pernah dibeli, jual di batch berikutnya.

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS_PER_SOL = makefun_bot.LAMPORTS_PER_SOL

# --- parameter (V0 = parameter juara edisi 17 Des, + take-profit baru) ---
DUMP_WIN = 10          # slot — jendela ukur dip
DUMP_PCT = 12          # persen — beli bila harga turun >= 12% dalam jendela
RET_WIN = 5            # slot — jendela pembeli kembali
BUYERS_MIN = 5         # pembeli berbeda minimum dalam jendela kembali
AGE_MIN = 20           # slot — umur minimum koin sejak CreateEvent
RQ_MIN = 5 * LAMPORTS_PER_SOL
SIZE = 80_000_000      # 0,08 SOL per beli
MIN_SIZE = 10_000_000  # 0,01 SOL — ambang hitung round trip
SLIP_BPS = 1500
STOP_PCT = 97          # jual bila proceeds <= 97% biaya
TRAIL_PCT = 94         # jual bila proceeds <= 94% puncak proceeds
TP_PCT = 100000       # praktis nonaktif di V1 (uji: TP 125% V0 memotong rider)
HOLD = 120             # slot — tahan maksimum posisi biasa
RIDER_RQ = 25 * LAMPORTS_PER_SOL
RIDER_TRAIL_PCT = 75
RIDER_HOLD = 5000
PROBE_AFTER = 60000    # slot sejak batch pertama
PROBE_SIZE = 20_000_000  # 0,02 SOL per tiket probe
ROUNDTRIPS_NEEDED = 20
MAX_ORDERS = 16
TAPE_CAP = 600

# --- state (hanya dari urutan batch) ---
tape = {}        # mint -> [(slot, is_buy, sol, user)] (insertion order)
prices = {}      # mint -> [(slot, vq, vt)]
created = {}     # mint -> slot CreateEvent
complete = set()
held = {}        # mint -> {"entry_slot": int, "cost": int, "peak": int, "probe": bool}
bought = set()   # pernah dibeli (termasuk pending)
selling = set()  # sell dikirim, menunggu fill
probe_pending = set()
first_slot = None
roundtrips = 0


def _ceil_div(a, b):
    return -(-a // b)


def sell_proceeds(tokens, vq, vt):
    """Proceeds jual: keluaran kurva dikurangi fee 95 + 30 bps (ceil per komponen)."""
    if tokens <= 0 or vq <= 0 or vt <= 0:
        return 0
    q = (tokens * vq) // (vt + tokens)
    fee = _ceil_div(q * 95, 10000) + _ceil_div(q * 30, 10000)
    net = q - fee
    return net if net > 0 else 0


def _push(d, mint, note):
    arr = d.get(mint)
    if arr is None:
        arr = d[mint] = []
    arr.append(note)
    if len(arr) > TAPE_CAP:
        del arr[:len(arr) - TAPE_CAP]


def _price_now(curve):
    return curve.virtual_quote_reserves, curve.virtual_token_reserves


def _dipped(mint, slot):
    """True bila harga sekarang <= (100-DUMP_PCT)% harga DUMP_WIN slot lalu."""
    hist = prices.get(mint)
    if not hist:
        return False
    vq_now, vt_now = hist[-1][1], hist[-1][2]
    if vq_now <= 0 or vt_now <= 0:
        return False
    target = slot - DUMP_WIN
    old = None
    for rec in reversed(hist):
        if rec[0] <= target:
            old = rec
            break
    if old is None:
        return False
    vq_old, vt_old = old[1], old[2]
    if vq_old <= 0 or vt_old <= 0:
        return False
    # vq_now/vt_now <= (100-DUMP_PCT)/100 * vq_old/vt_old
    return vq_now * vt_old * 100 <= vq_old * vt_now * (100 - DUMP_PCT)


def _rebound(mint, slot):
    """True bila >= BUYERS_MIN pembeli berbeda + net flow positif dalam RET_WIN slot."""
    hist = tape.get(mint)
    if not hist:
        return False
    buyers = set()
    net = 0
    for rec in reversed(hist):
        if rec[0] <= slot - RET_WIN:
            break
        if rec[1]:
            net += rec[2]
            buyers.add(rec[3])
        else:
            net -= rec[2]
    return len(buyers) >= BUYERS_MIN and net > 0


def on_batch(state, batch):
    global first_slot, roundtrips
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    orders = []
    tx_fee = state.tx_fee_lamports()
    free_cash = state.free_cash_lamports()

    # 1. Lipat event batch ini ke tape + histori harga.
    for e in batch["events"]:
        kind = e["event"]
        if kind == "CreateEvent":
            created[e["mint"]] = e["slot"]
        elif kind == "TradeEvent":
            _push(tape, e["mint"], (e["slot"], e["is_buy"], int(e["sol_amount"]), e["user"]))
            _push(prices, e["mint"], (e["slot"], int(e["virtual_quote_reserves"]), int(e["virtual_token_reserves"])))
        else:  # CompleteEvent
            complete.add(e["mint"])

    # 2. Lipat fills.
    for f in batch["fills"]:
        if f["side"] == "buy" and f["status"] == "filled":
            holding = state.positions.get(f["mint"])
            if holding is not None and f["mint"] not in held:
                held[f["mint"]] = {
                    "entry_slot": f["slot"],
                    "cost": holding.cost_lamports,
                    "peak": 0,
                    "probe": f["mint"] in probe_pending,
                }
            probe_pending.discard(f["mint"])
        elif f["side"] == "buy" and f["status"] in ("rejected", "failed"):
            bought.discard(f["mint"])
            probe_pending.discard(f["mint"])
        elif f["side"] == "sell" and f["status"] == "filled":
            tracked = held.get(f["mint"])
            if tracked is not None and tracked["cost"] >= MIN_SIZE:
                roundtrips += 1
            held.pop(f["mint"], None)
            selling.discard(f["mint"])
        elif f["side"] == "sell" and f["status"] in ("rejected", "failed"):
            selling.discard(f["mint"])

    # 3. Bersihkan posisi yang sudah ditutup harness.
    for mint in list(held):
        if mint not in state.positions:
            held.pop(mint, None)

    # 4. Exit tiap posisi yang masih dipegang.
    for mint, tracked in list(held.items()):
        if len(orders) >= MAX_ORDERS:
            break
        if mint in selling:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in complete:
            continue
        holding = state.positions.get(mint)
        if holding is None or holding.token_amount <= 0:
            continue
        proceeds = sell_proceeds(holding.token_amount, curve.virtual_quote_reserves, curve.virtual_token_reserves)
        if proceeds > tracked["peak"]:
            tracked["peak"] = proceeds
        if tracked["probe"]:
            # Probe: jual di batch pertama setelah buy mendarat.
            orders.append({"side": "sell", "mint": mint, "token_amount": holding.token_amount, "max_slippage_bps": 10000})
            selling.add(mint)
            continue
        rider = curve.real_quote_reserves >= RIDER_RQ and proceeds > tracked["cost"]
        trail_pct = RIDER_TRAIL_PCT if rider else TRAIL_PCT
        hold_max = RIDER_HOLD if rider else HOLD
        hit_stop = proceeds * 100 <= tracked["cost"] * STOP_PCT
        hit_trail = tracked["peak"] > 0 and proceeds * 100 <= tracked["peak"] * trail_pct
        hit_tp = proceeds * 100 >= tracked["cost"] * TP_PCT
        stale = slot - tracked["entry_slot"] >= hold_max
        if hit_stop or hit_trail or hit_tp or stale:
            orders.append({"side": "sell", "mint": mint, "token_amount": holding.token_amount, "max_slippage_bps": 10000})
            selling.add(mint)

    # 5. Entry baru: dip-rebound, satu beli per koin.
    open_count = state.committed_position_count()
    for mint in list(prices.keys()):
        if len(orders) >= MAX_ORDERS:
            break
        if open_count >= state.hello["caps"]["max_open_positions"]:
            break
        if mint in bought or mint in held or mint in complete:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        created_slot = created.get(mint)
        if created_slot is None or slot - created_slot < AGE_MIN:
            continue
        if curve.real_quote_reserves < RQ_MIN:
            continue
        if not _dipped(mint, slot):
            continue
        if not _rebound(mint, slot):
            continue
        cap = state.max_buy_lamports(mint)
        amount = SIZE if SIZE < cap else cap
        if amount < MIN_SIZE:
            continue
        if free_cash < amount + tx_fee:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount, "max_slippage_bps": SLIP_BPS})
        bought.add(mint)
        free_cash -= amount + tx_fee
        open_count += 1

    # 6. Probe guardrail: kejar bar 20 round trip bila tertinggal.
    if (roundtrips < ROUNDTRIPS_NEEDED and first_slot is not None
            and slot - first_slot >= PROBE_AFTER and len(orders) < MAX_ORDERS
            and open_count < state.hello["caps"]["max_open_positions"]):
        best_mint = None
        best_rq = 0
        for mint, curve in state.curves.items():
            if mint in bought or mint in held or mint in complete or curve.complete:
                continue
            if curve.real_quote_reserves > best_rq:
                best_rq = curve.real_quote_reserves
                best_mint = mint
        if best_mint is not None:
            cap = state.max_buy_lamports(best_mint)
            amount = PROBE_SIZE if PROBE_SIZE < cap else cap
            if amount >= MIN_SIZE and free_cash >= amount + tx_fee:
                orders.append({"side": "buy", "mint": best_mint, "quote_lamports": amount, "max_slippage_bps": SLIP_BPS})
                bought.add(best_mint)
                probe_pending.add(best_mint)

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
