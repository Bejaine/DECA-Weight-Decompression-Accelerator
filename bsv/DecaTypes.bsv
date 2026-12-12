// DecaTypes.bsv -- parameters, types and the pure combinational blocks.
//
// W and L are compile-time parameters:  bsc -D DECA_W=32 -D DECA_L=8
//   W = dense elements produced per chunk (8, 16, 32)
//   L = INT4 values dequantised per cycle  (4, 8, 16, 32;  L <= W)
// L is DECA's dequantisation capacity "Lq". DECA's own baseline for 4-bit
// formats is Lq = 4 x 8 big LUTs = 32, i.e. our (W=32, L=32) point.
//
// The blocks marked (* noinline *) become separate Verilog modules
// (module_<name>.v) so Yosys can report area per block with hierarchy kept.
package DecaTypes;

import Vector :: *;

`ifndef DECA_W
`define DECA_W 32
`endif
`ifndef DECA_L
`define DECA_L 8
`endif
`ifndef DECA_FIFO_DEPTH
`define DECA_FIFO_DEPTH 2
`endif
// Number of 512-element output tile buffers (DECA's TOut registers).
//   1 = single: the assembly register IS the output; the back end cannot
//       write the next tile until the consumer releases the current one.
//   2 = double (default, DECA's design): assemble one tile while the
//       consumer holds the other.  3+ = extra queued finished tiles.
`ifndef DECA_NOUT
`define DECA_NOUT 2
`endif
// Dequantiser (E5), `make DEQ=0|1`:
//   DEQ=0 (default)        hard-wired INT4 -> BF16 (dequantLanes, a fixed
//                          16-entry case per lane)
//   DEQ=1 (-D DECA_LOADABLE) loadable table, as in DECA: 16 x BF16 registers
//                          written by loadLut, read by L independent lanes
//                          (dequantTable). Any 4-bit format (INT4, NF4,
//                          FP4, ...) by loading different values.
// Front-end popcount, `make FE=0|1`:
//   FE=0 (default)         rl_front shifts the bitmap word by sub*W and
//                          popcounts the chunk every cycle (on the critical path)
//   FE=1 (-D DECA_FE_PRE)  putBitmap stores each chunk's popcount next to the
//                          word in bmQ (chunkCounts); rl_front picks mask and
//                          count with a ChunksPerWord:1 mux. Same cycles.
//   FE=2 (+ -D DECA_FE_LAST) instead of the count, store each chunk's plan:
//                          the `done` value of its last dequant cycle and
//                          that cycle's `take` (chunkPlans). rl_front's
//                          last = (done == lastDone), take = mux: no subtract
//                          or magnitude compare on the count. Same cycles.
// Expand network, `make EXP=0|1`:
//   EXP=0 (default)        W x W crossbar driven by a ripple prefix sum (expandXbar)
//   EXP=1 (-D DECA_BFLY)   inverse butterfly, lg W stages of 2x2 switches (expandBfly)

typedef `DECA_W           W;
typedef `DECA_L           L;
typedef `DECA_FIFO_DEPTH  InDepth;
typedef `DECA_NOUT        NOut;
typedef TMax#(1, TSub#(NOut, 1)) OutQDepth;   // finished-tile queue behind the assembly register
// Tiles between "first bitmap word accepted" and "tile done": one assembling,
// one in rl_front, plus every tile with a bitmap word waiting in bmQ.
typedef TAdd#(TDiv#(InDepth, 16), 4) TInDepth;

typedef 512                    TileElems;
typedef TDiv#(TileElems, W)    NChunks;         // chunks per tile
typedef TDiv#(32, W)           ChunksPerWord;   // chunks per 32-bit bitmap word
typedef TMax#(1, TDiv#(L, 8))  NzWords;         // 32-bit nz words ingested per cycle
typedef TMul#(NzWords, 32)     NzInBits;
// Aligner window, in nibbles: L (one cycle of work) + 8 (pad drop / slack)
// + one full ingest group. Guarantees progress and full-rate operation.
typedef TAdd#(L, TAdd#(8, TMul#(8, NzWords)))  NzBufNibs;
typedef TMul#(4, NzBufNibs)                    NzBufBits;

typedef Bit#(16)                 BF16;   // sign[15] exp[14:7] mant[6:0]
typedef Vector#(W, BF16)         Chunk;
typedef Vector#(TileElems, BF16) Tile;
typedef Bit#(TMul#(TileElems, 16)) TileBits;   // what the output queue holds

typedef struct {
   Bit#(NzInBits) data;     // word i in bits [32*i+31 : 32*i]; unused words = 0
   Bit#(4)        nWords;   // 1 .. NzWords
} NzIn deriving (Bits, Eq);

// bmQ entry with precomputed chunk popcounts (FE=1)
typedef Vector#(ChunksPerWord, Bit#(6)) ChunkCounts;
typedef struct {
   Bit#(7) lastDone;        // L * (max(1, ceil(k/L)) - 1): `done` in the chunk's last cycle
   Bit#(7) lastTake;        // k - lastDone: nonzeros taken in that cycle (0 if k = 0)
} ChunkPlan deriving (Bits);
typedef Vector#(ChunksPerWord, ChunkPlan) ChunkPlans;
typedef struct {
   Bit#(32)    word;
`ifdef DECA_FE_LAST
   ChunkPlans  k;           // k[c] = plan of chunk c of word (FE=2)
`else
   ChunkCounts k;           // k[c] = popcount of chunk c of word (FE=1)
`endif
} BmEnt deriving (Bits);

typedef struct {
   Bit#(W) mask;            // bitmap bits of this chunk, LSB = first element
   Chunk   sd;              // "sparse dequantised": nonzeros packed at the front
   Bit#(8) e;               // row scale exponent
} ExpIn deriving (Bits);

typedef struct {
   Chunk   dd;              // "dense dequantised"
   Bit#(8) e;
} SclIn deriving (Bits);

// --------------------------------------------------------------------------
// Dequantise: INT4 two's complement -> BF16 of the integer value.
// Must equal DEQ_LUT in python/deca/fmt.py.
// --------------------------------------------------------------------------
function BF16 dequantLut (Bit#(4) n);
   case (n)
      4'h0:    return 16'h0000;   // never stored (bitmap bit is cleared instead)
      4'h1:    return 16'h3F80;   //  1
      4'h2:    return 16'h4000;   //  2
      4'h3:    return 16'h4040;   //  3
      4'h4:    return 16'h4080;   //  4
      4'h5:    return 16'h40A0;   //  5
      4'h6:    return 16'h40C0;   //  6
      4'h7:    return 16'h40E0;   //  7
      4'h8:    return 16'hC100;   // -8
      4'h9:    return 16'hC0E0;   // -7
      4'hA:    return 16'hC0C0;   // -6
      4'hB:    return 16'hC0A0;   // -5
      4'hC:    return 16'hC080;   // -4
      4'hD:    return 16'hC040;   // -3
      4'hE:    return 16'hC000;   // -2
      default: return 16'hBF80;   // -1
   endcase
endfunction

(* noinline *)
function Vector#(L, BF16) dequantLanes (Vector#(L, Bit#(4)) nibs);
   Vector#(L, BF16) r = replicate(0);
   for (Integer i = 0; i < valueOf(L); i = i + 1)
      r[i] = dequantLut(nibs[i]);
   return r;
endfunction

// Loadable variant (DECA_DEQ = 1): every lane is a 16:1 read of the table.
typedef Vector#(16, BF16) DeqTable;

function DeqTable int4Table = map(dequantLut, genWith(fromInteger));

(* noinline *)
function Vector#(L, BF16) dequantTable (DeqTable tbl, Vector#(L, Bit#(4)) nibs);
   Vector#(L, BF16) r = replicate(0);
   for (Integer i = 0; i < valueOf(L); i = i + 1)
      r[i] = tbl[nibs[i]];
   return r;
endfunction

// Per-chunk popcounts of a bitmap word, computed when the word is enqueued
// (FE=1), so rl_front's critical path starts from registered counts.
(* noinline *)
function ChunkCounts chunkCounts (Bit#(32) word);
   Vector#(ChunksPerWord, Bit#(W)) c = unpack(word);
   ChunkCounts r = replicate(0);
   for (Integer i = 0; i < valueOf(ChunksPerWord); i = i + 1)
      r[i] = zeroExtend(pack(countOnes(c[i])));
   return r;
endfunction

// FE=2: per-chunk plans. `done` steps 0, L, 2L, ..., so the original
// last = (k - done <= L) holds exactly when done == lastDone, and then
// take = k - done = lastTake (L is a power of two).
(* noinline *)
function ChunkPlans chunkPlans (Bit#(32) word);
   Vector#(ChunksPerWord, Bit#(W)) c = unpack(word);
   ChunkPlans r = ?;
   for (Integer i = 0; i < valueOf(ChunksPerWord); i = i + 1) begin
      Bit#(7) k  = zeroExtend(pack(countOnes(c[i])));
      Bit#(7) ld = (k == 0) ? 0 : (((k - 1) >> valueOf(TLog#(L))) << valueOf(TLog#(L)));
      r[i] = ChunkPlan { lastDone: ld, lastTake: k - ld };
   end
   return r;
endfunction

// --------------------------------------------------------------------------
// SD fill: file this cycle's L dequantised values into SD slots
// [done, done+take). `done` only ever takes the values 0, L, 2L, ... (it is
// reset to 0 and advanced by L), so slot j can only receive lane j % L, and
// only in the cycle when done == L * (j / L). Each slot is therefore a plain
// 2:1 mux with a static source, not an L:1 mux.
// Own module, so its area is reported separately by Yosys.
// --------------------------------------------------------------------------
(* noinline *)
function Chunk sdFill (Chunk sd, Vector#(L, BF16) dq, Bit#(7) done, Bit#(7) take);
   Chunk r = sd;
   for (Integer j = 0; j < valueOf(W); j = j + 1) begin
      Integer lane = j % valueOf(L);
      Bit#(7) base = fromInteger(j - lane);
      if ((done == base) && (fromInteger(lane) < take))
         r[j] = dq[lane];
   end
   return r;
endfunction

// --------------------------------------------------------------------------
// Expand: prefix popcount over the mask gives each output slot its source
// index; a W x W crossbar routes the values. Slots with bit 0 output +0.0.
// (The running sum is written as a ripple; replace with a parallel-prefix
// tree if this stage limits Fmax.)
// --------------------------------------------------------------------------
(* noinline *)
function Chunk expandXbar (Bit#(W) mask, Chunk sd);
   Chunk   dd  = replicate(0);
   Bit#(7) idx = 0;
   for (Integer j = 0; j < valueOf(W); j = j + 1)
      if (mask[j] == 1'b1) begin
         dd[j] = sd[idx];
         idx   = idx + 1;
      end
   return dd;
endfunction

// --------------------------------------------------------------------------
// Expand on an inverse butterfly network (`make EXP=1`, -D DECA_BFLY): the
// O(W log W) alternative to expandXbar. Same function; see python/deca/bfly.py
// for the derivation. lg W stages, distance W/2 first; in a block [s, s+n)
// with midpoint m = s + n/2, the switch at offset o swaps iff
// ((o - P(m)) mod n) < n/2, where P(m) = popcount(mask[0:m]). The P(m) come
// from a popcount tree (bottom-up block counts, then top-down
// P(mid) = P(start) + count(left half)), i.e. 2 lg W adder levels instead of
// the crossbar's W-long ripple.
// --------------------------------------------------------------------------
(* noinline *)
function Chunk expandBfly (Bit#(W) mask, Chunk sd);
   Integer w  = valueOf(W);
   Integer lg = valueOf(TLog#(W));
   // pc[k][b] = popcount of mask block b of size 2^k
   Vector#(TAdd#(TLog#(W), 1), Vector#(W, Bit#(7))) pc = replicate(replicate(0));
   for (Integer j = 0; j < w; j = j + 1)
      pc[0][j] = zeroExtend(mask[j]);
   for (Integer k = 1; k <= lg; k = k + 1)
      for (Integer b = 0; b < w / (2 ** k); b = b + 1)
         pc[k][b] = pc[k-1][2*b] + pc[k-1][2*b+1];
   // pm[x] = P(x) for every block start / midpoint x
   Vector#(W, Bit#(7)) pm = replicate(0);
   for (Integer k = lg; k >= 1; k = k - 1) begin
      Integer n = 2 ** k;
      for (Integer s = 0; s < w; s = s + n)
         pm[s + n/2] = pm[s] + pc[k-1][2*(s/n)];
   end
   Chunk d = sd;
   for (Integer k = lg; k >= 1; k = k - 1) begin
      Integer n = 2 ** k;
      Integer h = n / 2;
      for (Integer s = 0; s < w; s = s + n)
         for (Integer o = 0; o < h; o = o + 1) begin
            Bit#(7) t = fromInteger(o) - pm[s + h];
            if (t[k-1] == 1'b0) begin             // (t mod n) < h
               BF16 a = d[s+o];
               d[s+o]   = d[s+o+h];
               d[s+o+h] = a;
            end
         end
   end
   Chunk dd = replicate(0);
   for (Integer j = 0; j < w; j = j + 1)
      if (mask[j] == 1'b1) dd[j] = d[j];
   return dd;
endfunction

// --------------------------------------------------------------------------
// Scale: multiply by 2^(e-127) = add (e-127) to the exponent field.
// Must equal scale_bf16 in python/deca/fmt.py.
// --------------------------------------------------------------------------
function BF16 scaleBF16 (BF16 x, Bit#(8) e);
   Bit#(1)  s   = x[15];
   Bit#(8)  ex  = x[14:7];
   Bit#(7)  m   = x[6:0];
   Bit#(10) tot = zeroExtend(ex) + zeroExtend(e);
   Bit#(10) adj = tot - 127;
   Bit#(8)  ne  = truncate(adj);
   BF16     r   = {s, ne, m};
   if (ex == 0)          r = 16'h0000;             // zero stays +0.0
   else if (tot <= 127)  r = {s, 15'h0000};        // underflow -> signed zero
   else if (tot >= 382)  r = {s, 8'hFE, 7'h7F};    // overflow  -> signed max finite
   return r;
endfunction

(* noinline *)
function Chunk scaleChunk (Chunk dd, Bit#(8) e);
   Chunk r = replicate(0);
   for (Integer j = 0; j < valueOf(W); j = j + 1)
      r[j] = scaleBF16(dd[j], e);
   return r;
endfunction

// --------------------------------------------------------------------------
// Aligner datapath: the funnel shifter (consume n nibbles) and the append
// shifter (place a fresh ingest group above the cnt nibbles already held).
// --------------------------------------------------------------------------
(* noinline *)
function Bit#(NzBufBits) alignConsume (Bit#(NzBufBits) buffer, Bit#(7) nNibs);
   Bit#(9) sh = {nNibs, 2'b00};
   return buffer >> sh;
endfunction

(* noinline *)
function Bit#(NzBufBits) alignAppend (Bit#(NzBufBits) buffer, Bit#(8) cntNibs, Bit#(NzInBits) data);
   Bit#(NzBufBits) wide = zeroExtend(data);
   Bit#(10)        sh   = {cntNibs, 2'b00};
   return buffer | (wide << sh);
endfunction

endpackage