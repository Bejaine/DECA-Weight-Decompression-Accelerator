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