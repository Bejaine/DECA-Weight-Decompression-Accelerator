// CFFifo.bsv -- a small conflict-free FIFO with explicit status methods.
//
// Why not the library FIFOF? Its notEmpty/notFull are scheduled *before* enq
// and deq, so a producer rule that tests notFull and a consumer rule that
// tests notEmpty on the same FIFO conflict, and bsc would fire only one of
// them per cycle. We need explicit status on both sides (to count stalls),
// so here every method reads start-of-cycle state and one rule commits the
// enq/deq requests at the end of the cycle. Nothing is combinationally
// bypassed: this costs one entry of capacity (use depth >= 2 for full
// throughput) and keeps every stage boundary registered.
//
// enq and deq are UNGUARDED: the caller must test notFull / notEmpty.
package CFFifo;

import Vector :: *;

interface CFFifo#(numeric type n, type t);
   method Bool   notFull;
   method Bool   notEmpty;
   method Bit#(8) count;      // entries held (start of cycle) representing fifo occupancy
   method t      first;
   method Action enq (t x);
   method Action deq;
endinterface

module mkCFFifo (CFFifo#(n, t))
   provisos (Bits#(t, tsz));

   Vector#(n, Reg#(t)) data  <- replicateM(mkRegU);
   Reg#(Bit#(8))       cnt   <- mkReg(0); // renamed the internal count register to avoid conflict with the count method
   RWire#(t)           enqW  <- mkRWire;
   PulseWire           deqW  <- mkPulseWire;

   (* fire_when_enabled, no_implicit_conditions *)
   rule rl_commit;
      Vector#(n, t) d = readVReg(data);
      Bit#(8)       c = cnt;
      if (deqW) begin
         for (Integer i = 0; i + 1 < valueOf(n); i = i + 1)
            d[i] = d[i + 1];
         c = c - 1;
      end
      if (enqW.wget matches tagged Valid .x) begin
         d[c] = x;
         c    = c + 1;
      end
      writeVReg(data, d);
      cnt <= c; // update the internal count register at the end of the cycle
   endrule

   method Bool   notFull  = (cnt < fromInteger(valueOf(n))); // check against the internal count register
   method Bool   notEmpty = (cnt != 0);
   method Bit#(8) count   = cnt; // return the internal count register
   method t      first    = data[0];
   method Action enq (t x);
      enqW.wset(x);
   endmethod
   method Action deq;
      deqW.send;
   endmethod
endmodule

// Stand-in with no state, for a queue that a configuration does not use
// (lets one module body instantiate either a real or an absent queue).
module mkNullCFFifo (CFFifo#(n, t))
   provisos (Bits#(t, tsz));
   method Bool   notFull  = False;
   method Bool   notEmpty = False;
   method Bit#(8) count   = 0;
   method t      first    = ?;
   method Action enq (t x) = noAction;
   method Action deq       = noAction;
endmodule

endpackage
