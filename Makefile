# DECA-style decompressor: build, simulate, synthesise.
#   make test                    Python golden + cycle-model tests (no Bluespec needed)
#   make sim W=32 L=8            build the Bluesim binary for one design point
#   make smoke                   bit-exact gate on the cycle model
#   make smoke1 W=8 L=8 BACKEND=both   one design point, Bluesim vs. twin
#   make smoke BACKEND=both      all nine points (run `make sims` first)
#   make sims / make e1 e2       all core design points / experiments
#   make verilog W=32 L=8        Verilog for synthesis
#   make synth-all plots         Yosys sweep, then the four plots
W       ?= 32
L       ?= 8
DEPTH   ?= 2
NOUT    ?= 2        # output tile buffers: 1 single, 2 double (default), 3 ...
BACKEND ?= cyclesim
TILES   ?= 32
JOBS    ?= 3        # parallel Yosys runs in synth-all (~2 GB RAM each)
# Where synth-merge writes; use e.g. results/yosys-0.68/synth.csv for another Yosys.
SYNTH_CSV ?= results/synth.csv # so a sweep can write somewhere other than results/synth.csv

# NOUT=2 keeps the old directory name, so existing builds and results stay valid
B        = build/W$(W)_L$(L)_D$(DEPTH)$(if $(filter-out 2,$(strip $(NOUT))),_O$(strip $(NOUT)))
BSC      = bsc
BSC_RTS  = +RTS -K512M -RTS   # more Haskell stack for bsc's elaborator at large W/L
BSCFLAGS = -aggressive-conditions -check-assert -show-schedule \
           -steps-warn-interval 1000000 -steps-max-intervals 20 \
           -D DECA_W=$(W) -D DECA_L=$(L) -D DECA_FIFO_DEPTH=$(DEPTH) -D DECA_NOUT=$(strip $(NOUT)) \
           -p bsv:+ -bdir $(B) -info-dir $(B)
PY       = PYTHONPATH=python python3
CORE     = 8:4 8:8 16:4 16:8 32:4 32:8
EXTRA    = 16:16 32:16 32:32
SRC      = $(wildcard bsv/*.bsv)

# Phony targets: don't create files named "test", "sim", etc.
.PHONY: test sim sims verilog synth synth-all synth-merge synth-buf smoke smoke1 e1 e2 e3 e6 e6-sims e6in e6in-sims fmax fmax-all fmax-merge plots clean
test:
	$(PY) -m pytest -q tests

sim: $(B)/simTb
$(B)/simTb: $(SRC)
	mkdir -p $(B)
	$(BSC) $(BSC_RTS) -sim $(BSCFLAGS) -simdir $(B) -g mkTb -u bsv/Tb.bsv
	$(BSC) -sim -bdir $(B) -simdir $(B) -e mkTb -o $(B)/simTb

verilog: $(B)/verilog/mkDecompressor.v
$(B)/verilog/mkDecompressor.v: $(SRC)
	mkdir -p $(B)/verilog
	$(BSC) $(BSC_RTS) -verilog $(BSCFLAGS) -vdir $(B)/verilog -g mkDecompressor -u bsv/Decompressor.bsv

synth: verilog
	synth/run_synth.sh $(W) $(L) $(DEPTH) $(strip $(NOUT))
	$(MAKE) --no-print-directory synth-merge

sims:
	@for p in $(CORE) $(EXTRA); do $(MAKE) --no-print-directory sim W=$${p%%:*} L=$${p##*:} || exit 1; done
# Verilog for all points first (bsc, sequential), then Yosys JOBS at a time.
synth-all:
	@for p in $(CORE) $(EXTRA); do $(MAKE) --no-print-directory verilog W=$${p%%:*} L=$${p##*:} || exit 1; done
	printf '%s\n' $(CORE) $(EXTRA) | xargs -P $(JOBS) -I{} sh -c \
	  'p={}; synth/run_synth.sh $${p%%:*} $${p##*:} $(DEPTH)'
	$(MAKE) --no-print-directory synth-merge
	@python3 -c "import csv; r=list(csv.reader(open('$(SYNTH_CSV)'))); w=[max(len(x[i]) for x in r) for i in range(len(r[0]))]; print(); [print('  '.join(c.ljust(n) for c,n in zip(x,w))) for x in r]"
synth-merge:
	@mkdir -p $(dir $(SYNTH_CSV))
	@python3 -c "import csv,glob,sys; f=sorted(glob.glob('build/*/synth/rows.csv'), key=lambda p: [int(x[1:]) for x in p.split('/')[1].split('_')[:2]]); r=[x for p in f for x in csv.DictReader(open(p))]; k=list(dict.fromkeys(c for x in r for c in x)); w=csv.DictWriter(open('$(SYNTH_CSV)','w',newline=''), k, restval='') if r else sys.exit('no synth rows yet'); w.writeheader(); w.writerows(r); print('$(SYNTH_CSV):', len(f), 'design points')"
# Area of NOUT = 1, 2, 3 at the E6 points; rows carry a `nout` column.
# Point SYNTH_CSV somewhere new: synth-merge gathers every build/*/synth.
synth-buf:
	@for p in $(E6PTS); do for n in 1 2 3; do $(MAKE) --no-print-directory verilog W=$${p%%:*} L=$${p##*:} NOUT=$$n || exit 1; done; done
	for p in $(E6PTS); do for n in 1 2 3; do echo $$p:$$n; done; done | xargs -P $(JOBS) -I{} sh -c \
	  'p={}; w=$${p%%:*}; r=$${p#*:}; l=$${r%%:*}; n=$${r##*:}; synth/run_synth.sh $$w $$l $(DEPTH) $$n'
	$(MAKE) --no-print-directory synth-merge

# Fmax: place and route on a Lattice ECP5 (LFE5U-85F, speed 6) with
# yowasp-nextpnr-ecp5, every E4 point; about 5-15 min per point.
FMAX_CSV ?= results/fmax/fmax.csv
# Fmax is a slow sweep, so run one point at a time (or in parallel with fmax-all).
fmax:
	$(MAKE) --no-print-directory verilog
	synth/fmax/run_fmax.sh $(W) $(L) $(DEPTH) $(strip $(NOUT))
# Run Fmax on all points in parallel.
fmax-all:
	@for p in $(CORE) $(EXTRA); do $(MAKE) --no-print-directory verilog W=$${p%%:*} L=$${p##*:} || exit 1; done
	printf '%s\n' $(CORE) $(EXTRA) | xargs -P $(JOBS) -I{} sh -c \
	  'p={}; synth/fmax/run_fmax.sh $${p%%:*} $${p##*:} $(DEPTH)'
	$(MAKE) --no-print-directory fmax-merge
# Merge all the fmax rows into one CSV file, sorted by W:L.
fmax-merge:
	@mkdir -p $(dir $(FMAX_CSV))
	@python3 -c "import csv,glob,sys; f=sorted(glob.glob('build/*/fmax/rows.csv'), key=lambda p: [int(x[1:]) for x in p.split('/')[1].split('_')[:2]]); r=[x for p in f for x in csv.DictReader(open(p))]; w=csv.DictWriter(open('$(FMAX_CSV)','w',newline=''), list(r[0].keys())) if r else sys.exit('no fmax rows yet'); w.writeheader(); w.writerows(r); print('$(FMAX_CSV):', len(f), 'design points')"

smoke:
	$(PY) -m deca.sweep smoke --backend $(BACKEND) --all --nout $(strip $(NOUT))
smoke1:
	$(PY) -m deca.sweep smoke --backend $(BACKEND) --only $(W):$(L) --nout $(strip $(NOUT))
e1:
	$(PY) -m deca.sweep e1 --backend $(BACKEND) --tiles 256 --all
e2:
	$(PY) -m deca.sweep e2 --backend $(BACKEND) --tiles 256 --all --weights $(wildcard results/tiles_*.npz)
# E6 output buffering: three design points at NOUT = 1, 2, 3
E6PTS = 32:32 32:8 16:16
e6-sims:
	@for p in $(E6PTS); do for n in 1 2 3; do $(MAKE) --no-print-directory sim W=$${p%%:*} L=$${p##*:} NOUT=$$n || exit 1; done; done
e6:
	$(PY) -m deca.sweep e6 --backend $(BACKEND) --tiles 64
# E6in input buffering: memory latency x input queue depth (DEPTH is compile-time)
E6IN_PTS    = 32:32 32:8
E6IN_DEPTHS = 2 4 8 16 32 64
e6in-sims:
	@for p in $(E6IN_PTS); do for d in $(E6IN_DEPTHS); do $(MAKE) --no-print-directory sim W=$${p%%:*} L=$${p##*:} DEPTH=$$d || exit 1; done; done
e6in:
	$(PY) -m deca.sweep e6in --backend $(BACKEND) --tiles 64
# E3 Roof-Surface regions on the default design (needs `make sims`)
e3:
	$(PY) -m deca.sweep e3 --backend $(BACKEND) --tiles 64
plots:
	$(PY) -m deca.plots

clean:
	rm -rf build vectors/*
