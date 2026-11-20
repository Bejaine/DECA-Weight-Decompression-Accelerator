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
package Tb;

import Vector       :: *;
import RegFile      :: *;
import DecaTypes    :: *;
import Decompressor :: *;

(* synthesize *)
module mkTb (Empty);

   Decompressor dut <- mkDecompressor;

   RegFile#(Bit#(12), Bit#(32)) bmMem  <- mkRegFileFullLoad("bitmap.hex");
   RegFile#(Bit#(14), Bit#(32)) nzMem  <- mkRegFileFullLoad("nz.hex");
   RegFile#(Bit#(12), Bit#(8))  scMem  <- mkRegFileFullLoad("scale.hex");
   RegFile#(Bit#(4),  Bit#(32)) cfgMem <- mkRegFileFullLoad("cfg.hex");

   Vector#(7, Reg#(Bit#(32))) cfg <- replicateM(mkReg(0));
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

   Reg#(Bit#(32)) cycle    <- mkReg(0);
   Reg#(Bit#(32)) credit   <- mkReg(0);
   Reg#(Bit#(32)) bmPtr    <- mkReg(0);
   Reg#(Bit#(32)) scPtr    <- mkReg(0);
   Reg#(Bit#(32)) nzPtr    <- mkReg(0);
   Reg#(Bit#(32)) busyCnt  <- mkReg(0);
   Reg#(Bit#(32)) tilesGot <- mkReg(0);
   Reg#(Bit#(32)) totalCyc <- mkReg(0);
   Reg#(Bit#(32)) holdCnt  <- mkReg(0);     // cycles left before releasing the buffer
   Reg#(Bool)     holding  <- mkReg(False);
   Reg#(Bool)     allIn    <- mkReg(False); // last tile accepted, waiting for its release

   // ---- load cfg.hex one entry per cycle, then start the DUT ---------------
   rule rl_init (!loaded);
      cfg[initIdx] <= cfgMem.sub(initIdx);
      if (initIdx == 6) loaded <= True;
      else              initIdx <= initIdx + 1;
   endrule

   rule rl_start (loaded && !started);
      dut.start(truncate(nTiles));
      started <= True;
   endrule

   // ---- memory model: B bits of credit per cycle, shared by the 3 streams --
   rule rl_feed (started && !finished && (cycle >= latency));
      Bit#(32) cap = (bBits > 72) ? bBits : 72;
      Bit#(32) c   = credit + bBits;
      if (c > cap) c = cap;

      if ((bmPtr < (nTiles << 4)) && dut.canPutBitmap && (c >= 32)) begin
         dut.putBitmap(bmMem.sub(truncate(bmPtr)));
         bmPtr <= bmPtr + 1;
         c = c - 32;
      end

      if ((scPtr < (nTiles << 4)) && dut.canPutScale && (c >= 8)) begin
         dut.putScale(scMem.sub(truncate(scPtr)));
         scPtr <= scPtr + 1;
         c = c - 8;
      end

      if ((nzPtr < nNz) && dut.canPutNz && (c >= 32)) begin
         Bit#(32) n = fromInteger(valueOf(NzWords));
         if ((nNz - nzPtr) < n) n = nNz - nzPtr;
         if ((c >> 5) < n)      n = c >> 5;
         Vector#(NzWords, Bit#(32)) ws = replicate(0);
         for (Integer i = 0; i < valueOf(NzWords); i = i + 1)
            if (fromInteger(i) < n) begin
               Bit#(32) a = nzPtr + fromInteger(i);
               ws[i] = nzMem.sub(truncate(a));
            end
         dut.putNz(NzIn { data: pack(ws), nWords: truncate(n) });
         nzPtr <= nzPtr + n;
         c = c - (n << 5);
      end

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
