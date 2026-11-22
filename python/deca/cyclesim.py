"""Cycle-accurate Python twin of bsv/Decompressor.bsv + bsv/Tb.bsv.

Every rule reads start-of-cycle state and all FIFOs commit at the end of the
cycle, exactly like the CFFifo in the RTL. Use it to (1) get E1/E2 numbers
before the Bluespec compiles, and (2) as the oracle when RTL cycle counts
disagree: the counters must match this model number for number.
"""
from dataclasses import dataclass
from .fmt import DEQ_LUT, scale_bf16

TILE = 512


class Fifo:
    def __init__(self, depth):
        self.depth, self.items, self._enq, self._deq = depth, [], None, False

    @property
    def not_full(self):
        return len(self.items) < self.depth

    @property
    def not_empty(self):
        return len(self.items) > 0

    @property
    def first(self):
        return self.items[0]

    def enq(self, x):
        assert self.not_full and self._enq is None
        self._enq = (x,)

    def deq(self):
        assert self.not_empty and not self._deq
        self._deq = True

    def commit(self):
        if self._deq:
            self.items.pop(0)
        if self._enq is not None:
            self.items.append(self._enq[0])
        self._enq, self._deq = None, False


@dataclass
class Counters:
    total: int = 0
    busy: int = 0
    bubble: int = 0
    in_empty: int = 0
    out_full: int = 0
    # latency counters (definitions in the Decompressor.bsv header)
    lat_front_sum: int = 0
    lat_front_max: int = 0
    lat_in_sum: int = 0
    lat_in_max: int = 0
    lat_out_sum: int = 0
    lat_first: int = 0


class Decompressor:
    def __init__(self, W, L, in_depth=2, nout=2):
        assert W in (8, 16, 32) and L in (4, 8, 16, 32) and L <= W
        self.W, self.L = W, L
        self.NZW = max(1, L // 8)                 # 32-bit nz words ingested / cycle
        self.CPW, self.NCH = 32 // W, TILE // W
        self.bmQ, self.scQ, self.nzQ = Fifo(in_depth), Fifo(in_depth), Fifo(in_depth)
        # Output buffering (DECA_NOUT): asm + outQ of nout-1 tiles; with
        # nout == 1 asm itself is handed over and fullQ marks it owned.
        assert nout >= 1
        self.single = nout == 1
        self.expQ, self.sclQ = Fifo(2), Fifo(2)
        self.outQ = Fifo(max(1, nout - 1))
        self.fullQ = Fifo(1)
        self.nzBuf = self.nzCnt = 0
        self.sub = self.row = self.done = self.phase = 0
        self.sd = [0] * W
        self.tilesTodo = self.tilesDone = 0
        self.wrChunk, self.asm = 0, [None] * self.NCH
        self.c = Counters()
        # latency instrumentation: free-running cycle count + timestamp FIFOs
        self.now, self.bmWord, self.firstSeen = 0, 0, False
        # tInQ: tiles from first bitmap word to done (incl. tiles waiting in bmQ)
        self.tInQ = Fifo(in_depth // 16 + 4)
        self.tStartQ, self.tDoneQ = Fifo(4), Fifo(max(1, nout - 1))

    # ---- interface methods that carry instrumentation ----------------------
    def put_bitmap(self, x):
        self.bmQ.enq(x)
        if self.bmWord == 0:
            self.tInQ.enq(self.now)
        self.bmWord = (self.bmWord + 1) & 15

    @property
    def tile_valid(self):
        return self.fullQ.not_empty if self.single else self.outQ.not_empty

    @property
    def tile_first(self):
        return [v for ch in self.asm for v in ch] if self.single else self.outQ.first

    def tile_deq(self):
        tile = self.tile_first
        (self.fullQ if self.single else self.outQ).deq()
        self.tDoneQ.deq()
        self.c.lat_out_sum += self.now - self.tDoneQ.first
        return tile

    # ---- rule: aligner + dequantise ---------------------------------------
    def rl_front(self):
        W, L, c = self.W, self.L, self.c
        buf, cnt = self.nzBuf, self.nzCnt
        if self.tilesDone < self.tilesTodo:
            hdr = self.bmQ.not_empty and self.scQ.not_empty
            mask = (self.bmQ.first >> (self.sub * W)) & ((1 << W) - 1) if hdr else 0
            k = bin(mask).count("1")
            rem = k - self.done
            last = rem <= L
            take = rem if last else L
            end_word = self.sub == self.CPW - 1
            tile_end = last and end_word and self.row == 15
            pad = (-(self.phase + take)) & 7 if tile_end else 0
            shift = take + pad
            if hdr and cnt >= shift:
                if (not last) or self.expQ.not_full:
                    sd = list(self.sd)
                    for i in range(L):
                        if i < take:
                            sd[self.done + i] = DEQ_LUT[(buf >> (4 * i)) & 0xF]
                    buf >>= 4 * shift
                    cnt -= shift
                    c.busy += 1
                    if self.row == 0 and self.sub == 0 and self.done == 0:
                        self.tStartQ.enq(self.now)
                    if last:
                        self.expQ.enq((mask, sd, self.scQ.first))
                        self.done = 0
                        if end_word:
                            self.bmQ.deq(); self.scQ.deq()
                            self.sub = 0
                            if self.row == 15:
                                self.row = 0; self.tilesDone += 1
                            else:
                                self.row += 1
                        else:
                            self.sub += 1
                    else:
                        self.done += L
                        self.sd = sd
                        c.bubble += 1
                    self.phase = 0 if tile_end else (self.phase + take) & 7
                else:
                    c.out_full += 1
            else:
                c.in_empty += 1
        if self.nzQ.not_empty and cnt <= L + 8:
            data, n = self.nzQ.first
            buf |= data << (4 * cnt)
            cnt += 8 * n
            self.nzQ.deq()
        self.nzBuf, self.nzCnt = buf, cnt

    # ---- rule: prefix popcount + crossbar ---------------------------------
    def rl_expand(self):
        if self.expQ.not_empty and self.sclQ.not_full:
            mask, sd, e = self.expQ.first
            self.expQ.deq()
            dd, idx = [0] * self.W, 0
            for j in range(self.W):
                if (mask >> j) & 1:
                    dd[j] = sd[idx]; idx += 1
            self.sclQ.enq((dd, e))

    # ---- rule: scale + tile assembly --------------------------------------
    def rl_scale(self):
        lastc = self.wrChunk == self.NCH - 1
        can_write = self.fullQ.not_full if self.single else ((not lastc) or self.outQ.not_full)
        if self.sclQ.not_empty and can_write:
            dd, e = self.sclQ.first
            self.sclQ.deq()
            o = [scale_bf16(x, e) for x in dd]
            if lastc:
                if self.single:
                    self.asm[self.wrChunk] = o
                    self.fullQ.enq(True)
                else:
                    t = list(self.asm); t[self.wrChunk] = o
                    self.outQ.enq([v for ch in t for v in ch])
                self.tDoneQ.enq(self.now)
                self.wrChunk = 0
                c = self.c
                lf = self.now - self.tStartQ.first
                li = self.now - self.tInQ.first
                self.tStartQ.deq(); self.tInQ.deq()
                c.lat_front_sum += lf; c.lat_in_sum += li
                c.lat_front_max = max(c.lat_front_max, lf)
                c.lat_in_max = max(c.lat_in_max, li)
                if not self.firstSeen:
                    c.lat_first, self.firstSeen = li, True
            else:
                self.asm[self.wrChunk] = o
                self.wrChunk += 1

    def step(self):
        self.rl_front(); self.rl_expand(); self.rl_scale()

    def commit(self):
        for q in (self.bmQ, self.scQ, self.nzQ, self.expQ, self.sclQ, self.outQ, self.fullQ,
                  self.tInQ, self.tStartQ, self.tDoneQ):
            q.commit()
        self.now += 1


def run(W, L, bitmap, nz, scales, n_tiles, B_bits=512, T=16, latency=0,
        in_depth=2, max_cycles=None, nout=2, R=0, M=0):
    """Testbench twin. bitmap/scales: 16 entries per tile; nz: word stream.
    R = cycles the consumer holds the output buffer after accepting a tile.
    M = memory latency per request: issued in cycle c, put into the input
    queue in cycle c + M; issued only if in flight + queued < in_depth.
    Returns (list of 512-entry tiles, Counters)."""
    dut = Decompressor(W, L, in_depth, nout)
    dut.tilesTodo = n_tiles
    bm_p = sc_p = nz_p = 0
    credit, cap = 0, max(B_bits, 40 + 32 * max(1, L // 8))   # >= one request per stream
    busy_cnt, tiles, cyc = 0, [], 0
    holding, hold_cnt, all_in, total = False, 0, False, None
    fly = {"bm": [], "sc": [], "nz": []}       # (issue cycle, payload), oldest first
    max_cycles = max_cycles or (20000 + n_tiles * 100000)
    while not all_in or holding:
        # feeder (memory model): B bits of credit per cycle, no banking beyond cap
        if cyc >= latency:
            credit = min(credit + B_bits, cap)
            direct = M == 0
            arr = {k: (not direct) and bool(v) and cyc - v[0][0] >= M for k, v in fly.items()}
            occ = {"bm": len(dut.bmQ.items), "sc": len(dut.scQ.items), "nz": len(dut.nzQ.items)}
            slot = {k: len(fly[k]) + occ[k] < in_depth for k in fly}
            iss = {}
            iss["bm"] = bm_p < 16 * n_tiles and credit >= 32 and slot["bm"]
            if iss["bm"]:
                credit -= 32
            iss["sc"] = sc_p < 16 * n_tiles and credit >= 8 and slot["sc"]
            if iss["sc"]:
                credit -= 8
            iss["nz"] = nz_p < len(nz) and credit >= 32 and slot["nz"]
            n = min(dut.NZW, len(nz) - nz_p, credit // 32)
            if iss["nz"]:
                credit -= 32 * n
            req = {"bm": bitmap[bm_p] if iss["bm"] else None,
                   "sc": scales[sc_p] if iss["sc"] else None,
                   "nz": (sum(nz[nz_p + i] << (32 * i) for i in range(n)), n) if iss["nz"] else None}
            put = {k: (iss[k] if direct else arr[k]) for k in fly}
            val = {k: (req[k] if direct else (fly[k][0][1] if arr[k] else None)) for k in fly}
            if put["bm"]:
                dut.put_bitmap(val["bm"])
            if put["sc"]:
                dut.scQ.enq(val["sc"])
            if put["nz"]:
                dut.nzQ.enq(val["nz"])
            if not direct:
                for k in fly:
                    if arr[k]:
                        fly[k].pop(0)
                    if iss[k]:
                        fly[k].append((cyc, req[k]))
            bm_p += iss["bm"]; sc_p += iss["sc"]
            if iss["nz"]:
                nz_p += n
        # consumer (TMUL stand-in): accept one tile, then busy for T cycles;
        # release the output buffer R cycles after accepting (at once if R=0)
        release = holding and hold_cnt == 0
        accept = busy_cnt == 0 and not all_in and not holding and dut.tile_valid
        if accept:
            tiles.append(dut.tile_first)
        if release or (accept and R == 0):
            dut.tile_deq()
        if release:
            holding = False
        elif holding:
            hold_cnt -= 1
        if busy_cnt:
            busy_cnt -= 1
        elif accept:
            if R:
                holding, hold_cnt = True, R - 1
            busy_cnt = T - 1 if T else 0
            if len(tiles) == n_tiles:
                all_in, total = True, cyc + 1
        dut.step()
        dut.commit()
        cyc += 1
        if cyc > max_cycles:
            raise RuntimeError("cycle model timeout (deadlock?)")
    dut.c.total = total
    return tiles, dut.c
