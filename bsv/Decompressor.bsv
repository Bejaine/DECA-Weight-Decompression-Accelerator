// Decompressor.bsv -- DECA-style tile decompressor.
//
//   bitmap words ->+-----------+  ExpIn  +--------+  SclIn  +-------+  Tile
//   scale bytes  ->| rl_front  |-------->| expand |-------->| scale |-------> consumer
//   nz words     ->| align+deq |  expQ   | xbar   |  sclQ   | +asm  |  outQ
//
// Output buffering (DECA_NOUT, see DecaTypes.bsv): asm is the tile being
// assembled; with NOut >= 2 finished tiles move to outQ (NOut-1 entries).
// With NOut = 1 there is no outQ: asm is handed to the consumer in place and
// fullQ marks it owned until tileDeq, so rl_scale waits for the release.
//                  +-----------+         +--------+         +-------+
//
// rl_front handles one W-element chunk at a time. A chunk with K nonzeros
// occupies it for max(1, ceil(K/L)) cycles; the cycles after the first are
// BUBBLES (DECA Sec. 6.2). Each cycle it takes up to L nibbles from the
// aligner window, dequantises them and files them into the SD register.
//
// Counters classify every cycle of rl_front while tiles are outstanding:
//   busy     did work (first cycle of a chunk or a bubble)
//   bubble   subset of busy: extra dequant cycles
//   inEmpty  wanted bitmap/scale/nibbles that were not there (memory-bound)
//   outFull  chunk finished but expQ was full (matrix/consumer-bound)
//
// Latency counters. Each tile gets three timestamps from a free-running cycle
// counter:
//   tIn     the tile's first bitmap word is accepted by putBitmap
//   tStart  rl_front does the first cycle of work on the tile's first chunk
//   tDone   rl_scale writes the finished tile into the output buffer (outQ);
//           the consumer can take it from the next cycle on
// and, when the consumer takes it, tDeq (tileDeq). Per tile we accumulate
//   latFront = tDone - tStart   decompression latency (pipeline only)
//   latIn    = tDone - tIn      input-to-output latency (adds input queueing)
//   latOut   = tDeq  - tDone    time the finished tile waits for the consumer
// as sums (divide by tiles for the mean) plus the max of latFront and latIn,
// and latFirst = latIn of tile 0 (cold-start latency).
//
// python/deca/cyclesim.py is a line-by-line twin of this file. If the two
// disagree on outputs OR on any counter, one of them has a bug.
package Decompressor;

import Vector    :: *;
import DecaTypes :: *;
import CFFifo    :: *;

interface Decompressor;
   method Action   start (Bit#(16) nTiles);     // decompress this many tiles
`ifdef DECA_LOADABLE
   method Action   loadLut (DeqTable t);        // DECA_DEQ = 1: write the dequant table
`endif
   // inputs: unguarded puts, test canPut* first
   method Bool     canPutBitmap;
   method Action   putBitmap (Bit#(32) w);
   method Bool     canPutScale;
   method Action   putScale (Bit#(8) e);
   method Bool     canPutNz;
   method Action   putNz (NzIn x);
   // input-queue occupancy, for a loader that reserves a slot per request
   // in flight (memory latency model in Tb.bsv)
   method Bit#(8)  bmCount;
   method Bit#(8)  scCount;
   method Bit#(8)  nzCount;
   // output: unguarded, test tileValid first
   method Bool     tileValid;
   method TileBits tileFirst;     // pack(Tile): element i in bits [16i+15:16i]
   method Action   tileDeq;
   // performance counters
   method Bit#(32) cntBusy;
   method Bit#(32) cntBubble;
   method Bit#(32) cntInEmpty;
   method Bit#(32) cntOutFull;
   // latency counters (see header)
   method Bit#(32) latFrontSum;
   method Bit#(32) latFrontMax;
   method Bit#(32) latInSum;
   method Bit#(32) latInMax;
   method Bit#(32) latOutSum;
   method Bit#(32) latFirst;
endinterface

(* synthesize *)
module mkDecompressor (Decompressor);

   Integer w   = valueOf(W);
   Integer l   = valueOf(L);
   Integer cpw = valueOf(ChunksPerWord);
   Integer nch = valueOf(NChunks);

   // ---- queues ------------------------------------------------------------
`ifdef DECA_FE_PRE
   CFFifo#(InDepth, BmEnt)    bmQ  <- mkCFFifo;   // word + per-chunk popcounts
`else
   CFFifo#(InDepth, Bit#(32)) bmQ  <- mkCFFifo;
`endif
   CFFifo#(InDepth, Bit#(8))  scQ  <- mkCFFifo;
   CFFifo#(InDepth, NzIn)     nzQ  <- mkCFFifo;
   CFFifo#(2, ExpIn)          expQ <- mkCFFifo;
   CFFifo#(2, SclIn)          sclQ <- mkCFFifo;
   Bool single = (valueOf(NOut) == 1);
   CFFifo#(OutQDepth, TileBits) outQ  <- (single ? mkNullCFFifo : mkCFFifo);   // + asm = NOut buffers
   CFFifo#(1, Bool)             fullQ <- (single ? mkCFFifo : mkNullCFFifo);   // NOut = 1: asm owned by consumer

   // ---- front-end state ---------------------------------------------------
   Reg#(Bit#(NzBufBits)) nzBuf <- mkReg(0);   // aligner window, nibble 0 at LSB
   Reg#(Bit#(8))         nzCnt <- mkReg(0);   // valid nibbles in the window
   Reg#(Bit#(6))         sub   <- mkReg(0);   // chunk index inside the bitmap word
   Reg#(Bit#(4))         row   <- mkReg(0);   // bitmap word (= tile row) index
   Reg#(Bit#(7))         done  <- mkReg(0);   // nonzeros of this chunk already dequantised
   Reg#(Bit#(3))         phase <- mkReg(0);   // nibbles consumed in this tile, mod 8
   Reg#(Chunk)           sd    <- mkRegU;     // sparse-dequantised register
`ifdef DECA_LOADABLE
   Reg#(DeqTable)        lut   <- mkReg(replicate(0));   // loadable dequant table (E5)
`endif

   Reg#(Bit#(16)) tilesTodo <- mkReg(0);
   Reg#(Bit#(16)) tilesDone <- mkReg(0);

   Reg#(Bit#(32)) cBusy    <- mkReg(0);
   Reg#(Bit#(32)) cBubble  <- mkReg(0);
   Reg#(Bit#(32)) cInEmpty <- mkReg(0);
   Reg#(Bit#(32)) cOutFull <- mkReg(0);

   // ---- latency instrumentation -------------------------------------------
   // Tiles between tIn and tDone: one assembling in the back end, one in
   // rl_front, plus every tile with a bitmap word waiting in bmQ (up to
   // InDepth/16 + 1), so TInDepth = InDepth/16 + 4 never fills; tStartQ only
   // ever holds the two tiles past rl_front. tDoneQ moves with outQ (or fullQ).
   Reg#(Bit#(32))             now       <- mkReg(0);
   Reg#(Bit#(4))              bmWord    <- mkReg(0);   // bitmap words accepted, mod 16
   CFFifo#(TInDepth, Bit#(32)) tInQ     <- mkCFFifo;   // first bitmap word accepted for each tile, used to compute input latency
   CFFifo#(4, Bit#(32))       tStartQ   <- mkCFFifo;
   CFFifo#(OutQDepth, Bit#(32)) tDoneQ  <- mkCFFifo;
   Reg#(Bit#(32))             lFrontSum <- mkReg(0);
   Reg#(Bit#(32))             lFrontMax <- mkReg(0);
   Reg#(Bit#(32))             lInSum    <- mkReg(0);
   Reg#(Bit#(32))             lInMax    <- mkReg(0);
   Reg#(Bit#(32))             lOutSum   <- mkReg(0);
   Reg#(Bit#(32))             lFirst    <- mkReg(0);
   Reg#(Bool)                 firstSeen <- mkReg(False);

   // ---- back-end state ----------------------------------------------------
   Reg#(Bit#(8))                 wrChunk <- mkReg(0);
   Vector#(NChunks, Reg#(Chunk)) asm     <- replicateM(mkRegU);   // tile being assembled

   (* fire_when_enabled, no_implicit_conditions *)
   rule rl_tick;
      now <= now + 1;
   endrule

   // =======================================================================
   // Stage 1: aligner + dequantise
   // =======================================================================
   (* fire_when_enabled, no_implicit_conditions *)
   rule rl_front;
      Bit#(NzBufBits) buffer = nzBuf;
      Bit#(8)         cnt    = nzCnt;

      if (tilesDone != tilesTodo) begin
         Bool    hdr     = bmQ.notEmpty && scQ.notEmpty;
`ifdef DECA_FE_PRE
         Vector#(ChunksPerWord, Bit#(W)) chunks = unpack(bmQ.first.word);
         Bit#(W) mask    = chunks[sub];
`ifdef DECA_FE_LAST
         ChunkPlan pl    = bmQ.first.k[sub];
         Bool    last    = (done == pl.lastDone);
         Bit#(7) take    = last ? pl.lastTake : fromInteger(l);
`else
         Bit#(7) k       = zeroExtend(bmQ.first.k[sub]);
`endif
`else
         Bit#(6) shamt   = sub * fromInteger(w);
         Bit#(W) mask    = truncate(bmQ.first >> shamt);
         Bit#(7) k       = zeroExtend(pack(countOnes(mask)));
`endif
`ifndef DECA_FE_LAST
         Bit#(7) rem     = k - done;
         Bool    last    = (rem <= fromInteger(l));
         Bit#(7) take    = last ? rem : fromInteger(l);
`endif
         Bool    endWord = (sub == fromInteger(cpw - 1));
         Bool    tileEnd = last && endWord && (row == 15);
         // Each tile's nibble stream is padded to a 32-bit boundary: drop the
         // pad together with the last real nibbles of the tile.
         Bit#(3) take3   = truncate(take);
         Bit#(3) pad     = tileEnd ? (0 - (phase + take3)) : 0;
         Bit#(7) shiftN  = take + zeroExtend(pad);

         if (hdr && (cnt >= zeroExtend(shiftN))) begin
            if (!last || expQ.notFull) begin
               Vector#(L, Bit#(4)) nibs = replicate(0);
               for (Integer i = 0; i < l; i = i + 1)
                  nibs[i] = buffer[4 * i + 3 : 4 * i];
`ifdef DECA_LOADABLE
               Vector#(L, BF16) dq = dequantTable(lut, nibs);
`else
               Vector#(L, BF16) dq = dequantLanes(nibs);
`endif

               Chunk sdN = sdFill(sd, dq, done, take);

               buffer = alignConsume(buffer, shiftN);
               cnt    = cnt - zeroExtend(shiftN);
               cBusy <= cBusy + 1;
               phase <= tileEnd ? 0 : (phase + take3);
               if ((row == 0) && (sub == 0) && (done == 0))
                  tStartQ.enq(now);

               if (last) begin
                  expQ.enq(ExpIn { mask: mask, sd: sdN, e: scQ.first });
                  done <= 0;
                  if (endWord) begin
                     bmQ.deq;
                     scQ.deq;
                     sub <= 0;
                     if (row == 15) begin
                        row       <= 0;
                        tilesDone <= tilesDone + 1;
                     end
                     else
                        row <= row + 1;
                  end
                  else
                     sub <= sub + 1;
               end
               else begin
                  done    <= done + fromInteger(l);
                  sd      <= sdN;
                  cBubble <= cBubble + 1;
               end
            end
            else
               cOutFull <= cOutFull + 1;
         end
         else
            cInEmpty <= cInEmpty + 1;
      end

      // Refill the window whenever a whole ingest group fits.
      if (nzQ.notEmpty && (cnt <= fromInteger(l + 8))) begin
         NzIn    x   = nzQ.first;
         Bit#(7) add = {x.nWords, 3'b000};
         buffer = alignAppend(buffer, cnt, x.data);
         cnt    = cnt + zeroExtend(add);
         nzQ.deq;
      end

      nzBuf <= buffer;
      nzCnt <= cnt;
   endrule

   // =======================================================================
   // Stage 2: expand (prefix popcount + crossbar)
   // =======================================================================
   rule rl_expand (expQ.notEmpty && sclQ.notFull);
      ExpIn x = expQ.first;
      expQ.deq;
`ifdef DECA_BFLY
      sclQ.enq(SclIn { dd: expandBfly(x.mask, x.sd), e: x.e });
`else
      sclQ.enq(SclIn { dd: expandXbar(x.mask, x.sd), e: x.e });
`endif
   endrule

   // =======================================================================
   // Stage 3: scale, assemble the tile, hand it to the output buffer
   // =======================================================================
   Bool lastChunk = (wrChunk == fromInteger(nch - 1));

   Bool canWrite  = single ? fullQ.notFull : (!lastChunk || outQ.notFull);

   rule rl_scale (sclQ.notEmpty && canWrite);
      SclIn x = sclQ.first;
      sclQ.deq;
      Chunk o = scaleChunk(x.dd, x.e);
      if (lastChunk) begin
         // In this branch wrChunk is always NChunks-1, so index statically.
         // (t[wrChunk] made bsc build an NChunks-way mux on all 8192 tile
         // bits, roughly 8k LUTs of pure overhead.)
         if (single) begin
            asm[nch - 1] <= o;
            fullQ.enq(True);
         end
         else begin
            Vector#(NChunks, Chunk) t = readVReg(asm);
            t[nch - 1] = o;
            // pack of the nested vector has the same layout as pack(concat(t))
            // but is far cheaper for bsc to elaborate than a 512-element Vector.
            outQ.enq(pack(t));
         end
         tDoneQ.enq(now);
         wrChunk <= 0;

         Bit#(32) lf = now - tStartQ.first;
         Bit#(32) li = now - tInQ.first;
         tStartQ.deq;
         tInQ.deq;
         lFrontSum <= lFrontSum + lf;
         lInSum    <= lInSum + li;
         if (lf > lFrontMax) lFrontMax <= lf;
         if (li > lInMax)    lInMax    <= li;
         if (!firstSeen) begin
            lFirst    <= li;
            firstSeen <= True;
         end
      end
      else begin
         asm[wrChunk] <= o;
         wrChunk      <= wrChunk + 1;
      end
   endrule

   // =======================================================================
   // Interface
   // =======================================================================
   method Action start (Bit#(16) nTiles);
      tilesTodo <= tilesTodo + nTiles;
   endmethod
`ifdef DECA_LOADABLE
   method Action loadLut (DeqTable t);
      lut <= t;
   endmethod
`endif

   method Bool   canPutBitmap = bmQ.notFull;
   method Action putBitmap (Bit#(32) x);
`ifdef DECA_FE_PRE
`ifdef DECA_FE_LAST
      bmQ.enq(BmEnt { word: x, k: chunkPlans(x) });
`else
      bmQ.enq(BmEnt { word: x, k: chunkCounts(x) });
`endif
`else
      bmQ.enq(x);
`endif
      if (bmWord == 0) tInQ.enq(now);
      bmWord <= bmWord + 1;
   endmethod

   method Bool   canPutScale = scQ.notFull;
   method Action putScale (Bit#(8) e);
      scQ.enq(e);
   endmethod

   method Bool   canPutNz = nzQ.notFull;
   method Action putNz (NzIn x);
      nzQ.enq(x);
   endmethod

   method Bit#(8) bmCount = bmQ.count;
   method Bit#(8) scCount = scQ.count;
   method Bit#(8) nzCount = nzQ.count;

   method Bool   tileValid = single ? fullQ.notEmpty : outQ.notEmpty;
   method TileBits tileFirst = single ? pack(readVReg(asm)) : outQ.first;
   method Action tileDeq;
      if (single) fullQ.deq; else outQ.deq;
      tDoneQ.deq;
      lOutSum <= lOutSum + (now - tDoneQ.first);
   endmethod

   method Bit#(32) cntBusy    = cBusy;
   method Bit#(32) cntBubble  = cBubble;
   method Bit#(32) cntInEmpty = cInEmpty;
   method Bit#(32) cntOutFull = cOutFull;

   method Bit#(32) latFrontSum = lFrontSum;
   method Bit#(32) latFrontMax = lFrontMax;
   method Bit#(32) latInSum    = lInSum;
   method Bit#(32) latInMax    = lInMax;
   method Bit#(32) latOutSum   = lOutSum;
   method Bit#(32) latFirst    = lFirst;

endmodule

endpackage
