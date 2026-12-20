# Z80 binaries (bin/SNAPCAS.COM, bin/SERVICE.BIN, bin/MULTI.BIN), symbols, test games, and sjasmplus.

SJASMPLUS_VERSION := 1.24.0
SJASMPLUS_URL     := https://github.com/z00m128/sjasmplus/releases/download/v$(SJASMPLUS_VERSION)/sjasmplus-$(SJASMPLUS_VERSION)-src.tar.xz
SJASMPLUS_SHA256  := 0b5013f07e8d8505f9e296529655668b6fdf0268625c19e883b0fff484e209f1
SJASMPLUS         := $(CACHE)/tools/sjasmplus

SNAPCAS_SRC := src/snapcas.asm src/plan.inc src/segments.inc src/records.inc src/messages.inc src/service.inc src/slots.inc src/worker.inc src/version.inc
SERVICE_SRC := src/service.asm src/service.inc src/tape.inc
SYMBOLS     := $(OUT)/snapcas.sym $(OUT)/service.sym $(OUT)/multi.sym

TEST_GAME_NAMES := borrow contract guard subrom
TEST_GAMES      := $(foreach g,$(TEST_GAME_NAMES),$(OUT)/$(g).bin $(OUT)/$(g).sym)

BINARIES := bin/SNAPCAS.COM bin/SERVICE.BIN bin/MULTI.BIN

all: $(BINARIES) $(SYMBOLS)

bin/SNAPCAS.COM: $(SNAPCAS_SRC) $(SJASMPLUS)
	mkdir -p bin
	$(SJASMPLUS) --nologo --raw=$@ $<

# Symbol files are built separately from bin/ so a fresh clone gets symbols without dirtying git.
$(OUT)/snapcas.sym: $(SNAPCAS_SRC) $(SJASMPLUS)
	mkdir -p $(OUT)
	$(SJASMPLUS) --nologo --sym=$@ $<

# Assemble at FCE1h, FBE1h (page 3 relocs), and +0111h (code-block relocs) for tools/relocs.py.
# The three- and four-side variant shares the entries and the T0 code.
# Separate intermediates keep parallel builds independent.
bin/MULTI.BIN $(OUT)/multi.sym: SIDE_FLAGS = -DMULTISIDE
bin/MULTI.BIN: SERVICE_PREFIX = $(OUT)/multi
bin/SERVICE.BIN: SERVICE_PREFIX = $(OUT)/service
bin/SERVICE.BIN bin/MULTI.BIN: $(SERVICE_SRC) tools/relocs.py $(SJASMPLUS)
	mkdir -p bin $(OUT)
	$(SJASMPLUS) --nologo $(SIDE_FLAGS) --raw=$(SERVICE_PREFIX)-fc.bin --exp=$(SERVICE_PREFIX)-fc.exp $<
	$(SJASMPLUS) --nologo $(SIDE_FLAGS) -DP3_PAGE=0FBh --raw=$(SERVICE_PREFIX)-fb.bin --exp=$(SERVICE_PREFIX)-fb.exp $<
	$(SJASMPLUS) --nologo $(SIDE_FLAGS) -DCODE_MOVED=0FE0Ch --raw=$(SERVICE_PREFIX)-cm.bin --exp=$(SERVICE_PREFIX)-cm.exp $<
	python3 -I tools/relocs.py $(SERVICE_PREFIX)-fc.bin $(SERVICE_PREFIX)-fc.exp $(SERVICE_PREFIX)-fb.bin $(SERVICE_PREFIX)-fb.exp \
	  $(SERVICE_PREFIX)-cm.bin $(SERVICE_PREFIX)-cm.exp $@

$(OUT)/service.sym $(OUT)/multi.sym: $(SERVICE_SRC) $(SJASMPLUS)
	mkdir -p $(OUT)
	$(SJASMPLUS) --nologo $(SIDE_FLAGS) --sym=$@ --exp=$(@:.sym=.exp) $<

$(TEST_GAME_NAMES:%=$(OUT)/%.bin): $(OUT)/%.bin: tests/%.asm $(SJASMPLUS)
	mkdir -p $(OUT)
	$(SJASMPLUS) --nologo --raw=$@ $<

$(TEST_GAME_NAMES:%=$(OUT)/%.sym): $(OUT)/%.sym: tests/%.asm $(SJASMPLUS)
	mkdir -p $(OUT)
	$(SJASMPLUS) --nologo --sym=$@ $<

$(SJASMPLUS): $(DL)/sjasmplus-$(SJASMPLUS_VERSION)-src.tar.xz
	rm -rf $(CACHE)/tools/src
	mkdir -p $(CACHE)/tools/src
	tar -xJf $< -C $(CACHE)/tools/src
	$(MAKE) -C $(CACHE)/tools/src/sjasmplus-$(SJASMPLUS_VERSION)
	cp $(CACHE)/tools/src/sjasmplus-$(SJASMPLUS_VERSION)/sjasmplus $@

$(DL)/sjasmplus-$(SJASMPLUS_VERSION)-src.tar.xz:
	python3 -I tools/fetch.py $(SJASMPLUS_URL) $(SJASMPLUS_SHA256) $@
