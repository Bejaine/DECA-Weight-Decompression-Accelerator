// Tb.bsv -- Bluesim testbench: memory model, consumer model, counters.
//
// Reads bitmap.hex / nz.hex / scale.hex / cfg.hex from the CURRENT DIRECTORY
// (the sweep script cd's into each run directory). Prints
//   ROW <tile> <row> <512-bit hex>   32 BF16 per row, element 0 in the low 16 bits
//   CSV,W,L,B_bits,T,ntiles,total,busy,bubble,in_empty,out_full,
//       lat_front_sum,lat_front_max,lat_in_sum,lat_in_max,lat_out_sum,lat_first
// python/deca/vectors.py::parse_sim_output reads both.
//
// cfg.hex: [0] nTiles  [1] B = memory bits per cycle  [2] T = consumer period
//          [3] memory latency (cycles)  [4] nz words in stream  [5] watchdog
//          [6] R = cycles the consumer holds the output buffer after accepting
//              a tile (0 = copies it out at once; T = reads it in place)
//          [7] M = memory latency per request (cycles). A request issued in
//              cycle c is put into the DUT's input queue in cycle c + M. Like
//              DECA's load queue, a request is only issued when its queue slot
//              is free: in flight + queued < depth. M = 0 is the old model.
package Tb;

import Vector       :: *;
import RegFile      :: *;
import FIFOF        :: *;
import DecaTypes    :: *;
import Decompressor :: *;

(* synthesize *)
module mkTb (Empty);

   Decompressor dut <- mkDecompressor;

   RegFile#(Bit#(12), Bit#(32)) bmMem  <- mkRegFileFullLoad("bitmap.hex");
   RegFile#(Bit#(14), Bit#(32)) nzMem  <- mkRegFileFullLoad("nz.hex");
   RegFile#(Bit#(12), Bit#(8))  scMem  <- mkRegFileFullLoad("scale.hex");
   RegFile#(Bit#(4),  Bit#(32)) cfgMem <- mkRegFileFullLoad("cfg.hex");

   Vector#(8, Reg#(Bit#(32))) cfg <- replicateM(mkReg(0));
   Reg#(Bit#(4)) initIdx  <- mkReg(0);
   Reg#(Bool)    loaded   <- mkReg(False);
   Reg#(Bool)    started  <- mkReg(False);
   Reg#(Bool)    finished <- mkReg(False);

   Bit#(32) nTiles  = cfg[0];
   Bit#(32) bBits   = cfg[1];
   Bit#(32) tCons   = cfg[2];
   Bit#(32) latency = cfg[3];
   Bit#(32) nNz     = cfg[4];
   Bit#(32) wdog    = cfg[5];
   Bit#(32) rHold   = cfg[6];
   Bit#(32) mLat    = cfg[7];

   Reg#(Bit#(32)) cycle    <- mkReg(0);
   Reg#(Bit#(32)) credit   <- mkReg(0);
   Reg#(Bit#(32)) bmPtr    <- mkReg(0);
   Reg#(Bit#(32)) scPtr    <- mkReg(0);
   Reg#(Bit#(32)) nzPtr    <- mkReg(0);
   Reg#(Bit#(32)) busyCnt  <- mkReg(0);
   Reg#(Bit#(32)) tilesGot <- mkReg(0);
   Reg#(Bit#(32)) totalCyc <- mkReg(0);
   // memory latency model: requests in flight queues for bitmap, scale, and nz, with their issue cycle
   Integer qd = valueOf(InDepth) + 1;
   FIFOF#(Tuple2#(Bit#(32), Bit#(32))) bmFly <- mkUGSizedFIFOF(qd);
   FIFOF#(Tuple2#(Bit#(32), Bit#(8)))  scFly <- mkUGSizedFIFOF(qd);
   FIFOF#(Tuple2#(Bit#(32), NzIn))     nzFly <- mkUGSizedFIFOF(qd);
   Reg#(Bit#(8))  bmInFly  <- mkReg(0);
   Reg#(Bit#(8))  scInFly  <- mkReg(0);
   Reg#(Bit#(8))  nzInFly  <- mkReg(0);
   Reg#(Bit#(32)) holdCnt  <- mkReg(0);     // cycles left before releasing the buffer
   Reg#(Bool)     holding  <- mkReg(False);
   Reg#(Bool)     allIn    <- mkReg(False); // last tile accepted, waiting for its release

   // ---- load cfg.hex one entry per cycle, then start the DUT ---------------
   rule rl_init (!loaded);
      cfg[initIdx] <= cfgMem.sub(initIdx);
      if (initIdx == 7) loaded <= True;
      else              initIdx <= initIdx + 1;
   endrule

   rule rl_start (loaded && !started);
      dut.start(truncate(nTiles));
`ifdef DECA_LOADABLE
      // same cycle as start: rl_front first reads the table a cycle later,
      // so timing is identical to the hard-wired build (same cycle twin)
      dut.loadLut(int4Table);
`endif
      started <= True;
   endrule

   // ---- memory model: B bits of credit per cycle, shared by the 3 streams --
   rule rl_feed (started && !finished && (cycle >= latency));
      // credit cap: B, but at least one request of every stream (bitmap word,
      // scale byte, a full nz group), so a whole group can be requested
      Bit#(32) minCap = fromInteger(40 + 32 * valueOf(NzWords));
      Bit#(32) cap = (bBits > minCap) ? bBits : minCap;
      Bit#(32) c   = credit + bBits;
      if (c > cap) c = cap;
      Bool     direct = (mLat == 0);
      Bit#(8)  depth  = fromInteger(valueOf(InDepth));

      // arrivals (M > 0): the oldest request of a stream lands M cycles after issue
      Bool bmArr = !direct && bmFly.notEmpty && ((cycle - tpl_1(bmFly.first)) >= mLat);
      Bool scArr = !direct && scFly.notEmpty && ((cycle - tpl_1(scFly.first)) >= mLat);
      Bool nzArr = !direct && nzFly.notEmpty && ((cycle - tpl_1(nzFly.first)) >= mLat);

      // issue: bandwidth credit AND a reserved queue slot (in flight + queued < depth)
      Bool bmIss = (bmPtr < (nTiles << 4)) && (c >= 32) && ((bmInFly + dut.bmCount) < depth);
      if (bmIss) c = c - 32;
      Bool scIss = (scPtr < (nTiles << 4)) && (c >= 8) && ((scInFly + dut.scCount) < depth);
      if (scIss) c = c - 8;
      Bool nzIss = (nzPtr < nNz) && (c >= 32) && ((nzInFly + dut.nzCount) < depth);
      Bit#(32) n = fromInteger(valueOf(NzWords));
      if ((nNz - nzPtr) < n) n = nNz - nzPtr;
      if ((c >> 5) < n)      n = c >> 5;
      Vector#(NzWords, Bit#(32)) ws = replicate(0);
      for (Integer i = 0; i < valueOf(NzWords); i = i + 1)
         if (fromInteger(i) < n) begin
            Bit#(32) a = nzPtr + fromInteger(i);
            ws[i] = nzMem.sub(truncate(a));
         end
      NzIn nzReq = NzIn { data: pack(ws), nWords: truncate(n) };
      if (nzIss) c = c - (n << 5);

      Bit#(32) bmReq = bmMem.sub(truncate(bmPtr));
      Bit#(8)  scReq = scMem.sub(truncate(scPtr));

      // one put per stream per cycle: the issued request (M = 0) or the arrival
      Bool bmPut = direct ? bmIss : bmArr;
      Bool scPut = direct ? scIss : scArr;
      Bool nzPut = direct ? nzIss : nzArr;
      if (bmPut) dut.putBitmap(direct ? bmReq : tpl_2(bmFly.first));
      if (scPut) dut.putScale(direct ? scReq : tpl_2(scFly.first));
      if (nzPut) dut.putNz(direct ? nzReq : tpl_2(nzFly.first));

      if (!direct) begin
         if (bmIss) bmFly.enq(tuple2(cycle, bmReq));
         if (scIss) scFly.enq(tuple2(cycle, scReq));
         if (nzIss) nzFly.enq(tuple2(cycle, nzReq));
         if (bmArr) bmFly.deq;
         if (scArr) scFly.deq;
         if (nzArr) nzFly.deq;
         bmInFly <= bmInFly + (bmIss ? 1 : 0) - (bmArr ? 1 : 0);
         scInFly <= scInFly + (scIss ? 1 : 0) - (scArr ? 1 : 0);
         nzInFly <= nzInFly + (nzIss ? 1 : 0) - (nzArr ? 1 : 0);
      end
      if (bmIss) bmPtr <= bmPtr + 1;
      if (scIss) scPtr <= scPtr + 1;
      if (nzIss) nzPtr <= nzPtr + n;
      credit <= c;
   endrule

   // ---- cycle counter + watchdog + consumer model, in ONE rule ------------
   // (Kept together on purpose: as separate rules, the counter rule wrote
   // `cycle` while the consumer read it, and the consumer wrote
   // `tilesGot`/`finished` while the counter read them, so bsc could order
   // them neither way and the consumer never fired.)
   rule rl_cycle (started && !finished);
      cycle <= cycle + 1;
      if (cycle > wdog) begin
         $display("TIMEOUT after %0d cycles, %0d tiles out", cycle, tilesGot);
         $finish(1);
      end

      // consumer: accept a tile, then stay busy for T cycles. It releases the
      // output buffer (tileDeq) R cycles after accepting, or at once if R = 0.
      // (One tileDeq call site: bsc rejects two calls of one method in a rule.)
      Bool doRelease = holding && (holdCnt == 0);
      Bool accept  = (busyCnt == 0) && !allIn && !holding && dut.tileValid;
      if (doRelease || (accept && (rHold == 0)))
         dut.tileDeq;
      if (doRelease) begin
         holding <= False;
         if (allIn) finished <= True;
      end
      else if (holding)
         holdCnt <= holdCnt - 1;

      if (busyCnt != 0)
         busyCnt <= busyCnt - 1;
      else if (accept) begin
         Bit#(8192) bits = dut.tileFirst;
         if (rHold != 0) begin
            holding <= True;
            holdCnt <= rHold - 1;
         end
         for (Integer r = 0; r < 16; r = r + 1) begin
            Bit#(512) rb = bits[512 * r + 511 : 512 * r];
            Bit#(8)   rr = fromInteger(r);
            $display("ROW %0d %0d %h", tilesGot, rr, rb);
         end
         tilesGot <= tilesGot + 1;
         busyCnt  <= (tCons == 0) ? 0 : (tCons - 1);
         if ((tilesGot + 1) == nTiles) begin
            allIn    <= True;
            totalCyc <= cycle + 1;
            if (rHold == 0) finished <= True;
         end
      end
   endrule

   rule rl_report (finished);
      Bit#(32) wv = fromInteger(valueOf(W));
      Bit#(32) lv = fromInteger(valueOf(L));
      $display("CSV,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",
               wv, lv, bBits, tCons, nTiles, totalCyc,
               dut.cntBusy, dut.cntBubble, dut.cntInEmpty, dut.cntOutFull,
               dut.latFrontSum, dut.latFrontMax, dut.latInSum, dut.latInMax,
               dut.latOutSum, dut.latFirst);
      $finish(0);
   endrule

endmodule

endpackage
