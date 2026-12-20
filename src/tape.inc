;; The tape service's data and routines (docs/internals/service-and-resident.md, Tape service), which
;; service.asm assembles twice: in the code segment, which runs in page 0 and
;; reads the tape through the reader in page 3, and in T0 for the mode without
;; a part in page 3 (T0MODE), which reads the tape through a borrowed page 1 or
;; 2. The module that includes this file sets T0MODE. The second copy is in
;; the module t0m, so its labels are t0m.D_POS, t0m.tapion and so on.
;; MULTI selects three or four sides in the code segment only. The original
;; code and the compact T0 service retain their two-side layout.
;;
;; TAPION and TAPIN behave as the BIOS's: carry clear on success, set when
;; CTRL+STOP is held, and they run with interrupts off, as the BIOS's do.

; The data, at the start of each copy (FORMATS.md, The code segment). build.py
; fills in each field by its name, except where the restorer does, and a
; position counts bytes from the start of the first tape segment.
D_POS:    ds 3,0        ; the tape position at the snapshot
D_S1END:  ds 3,0        ; padded end of side 1 (current side in MULTI)
D_TOTAL:  ds 3,0        ; end of the last side
D_START:  ds 3,0        ; side 1's start
D_HEADER: db 1Fh,0A6h,0DEh,0BAh,0CCh,13h,7Dh,74h  ; the CAS header (FORMATS.md, CAS data)
; restorer: the tape's segments in order, the code segment first.
        if T0MODE
D_SEGS:   ds T_SEGS_MAX,0
; The borrowed page (docs/internals/service-and-resident.md, Without a part in page 3). next_byte reads
; these 6 bytes in this order.
D_PAGE:   db 0          ; the game's slot register while TAPIN borrows the page
D_PAGE_MASK: db 0       ; the slot register's mask that clears the page's bits
D_PAGE_SLOT: db 0       ; restorer: DOS's mapper's slot in the page's bits
D_PAGE_PORT: db 0       ; the page's mapper register's port, FDh or FEh
D_PAGE_HIGH: db 0       ; the high byte of the page's first address
D_PAGE_SEG:  db 0       ; the game's segment in the page
        else
D_SEGS:   ds SEGS_MAX,0
D_MODE:   db 0          ; restorer: 1 for the manual tape of /M, 0 for the
                        ; automatic tape (docs/internals/service-and-resident.md, The manual tape)
        endif
; The flash's data (mark).
D_BORDER: dw 0          ; where the game's VDP register 7 is: RG7SAV or D_VDP7
D_FRAMES: db 0          ; the frames in 0.1 second
D_VDP7:   db 0          ; the snapshot's VDP register 7
D_SIDE:   db 0          ; zero-based index of the selected side
D_SCREEN: dw 0          ; where the game's VDP register 1 is: RG1SAV or D_VDP1
D_VDP1:   db 0          ; the snapshot's VDP register 1
D_TWO:    db 0          ; 1 when the tape has a side 2
        if !T0MODE
D_SAVE:   ds 3,0        ; TAPIN's position while it looks for a header
D_S1REAL: ds 3,0        ; end before padding (current side in MULTI)
        if MULTI
D_COUNT:  db 0          ; number of side records at D_TABLE
        endif
again:    dw 0          ; where the manual tape's read starts again
again_sp: dw 0          ; that read's stack pointer
        endif

; The colours of the flash after GRAPH, CODE and RETURN, and when the position
; changes side or goes back to a side's start by itself.
SIDE_A  equ 3                   ; light green
SIDE_B  equ 9                   ; light red
PLAY    equ 11                  ; light yellow, after RETURN on the manual tape

tapion:
        di
        call keys
        ret c                   ; CTRL+STOP
        if !T0MODE
        ld hl,.search
        call manual
        jr z,.auto
        ; The manual tape: next_byte waits for the keys when it is stopped. A
        ; game that stopped the motor without the service, through the BIOS in
        ; ROM or with its own write, left PPI port C bit 4 set, and the tape
        ; stops too. TAPION starts the motor, as the BIOS's does.
        in a,(0AAh)
        bit 4,a
        jr z,.search
        res 4,a
        out (0AAh),a
        call stop
        jr .search
.auto:
        endif
        if MULTI
        call navigate
        cp 0FFh
        jr z,.search
        ld d,a
        call release
        ret c
        ld a,d
        call select_side
        else
        push bc
        bit 2,c
        call z,side_a           ; GRAPH
        pop bc
        bit 4,c
        call z,side_b           ; CODE
        endif
        ; Find the next header at a multiple of 8 bytes.
.search:
        call keys
        ret c
.align:
        ld a,(D_POS)
        and 7
        jr z,.header
        call next_byte
        if !T0MODE
        ret c                   ; CTRL+STOP while the stopped manual tape waits
        endif
        jr .align
.header:
        ld hl,D_HEADER
        ld b,8
.compare:
        push bc
        push hl
        call next_byte
        pop hl
        pop bc
        if !T0MODE
        ret c                   ; CTRL+STOP, as above
        endif
        cp (hl)
        jr nz,.search
        inc hl
        djnz .compare
        or a
        ret

tapin:
        di
        call keys
        ret c                   ; CTRL+STOP
        if !T0MODE
        ld hl,.again
        call manual
.again:
        ; The TAPIN that reaches padding waits while the tape is turned
        ; over and returns FFh, as the BIOS does in openMSX. The next
        ; TAPIN reads the new side.
        ld hl,D_POS
        ld de,D_S1REAL
        call lt24
        jr c,.aligned
        ld hl,D_POS
        ld de,D_S1END
        call lt24
        if MULTI
        jr c,.pad
        ; CTRL+STOP may have interrupted a manual turn at the padded end.
        ; Finish the turn before saving the position for the header probe.
        call wait
        ret c
        jr .aligned
        else
        jr nc,.aligned
        endif
.pad:
        ld hl,D_S1END
        ld de,D_POS
        ld bc,3
        ldir
        if MULTI
        call wrap
        else
        ; The manual tape stops at side 1's end, and the read waits there.
        ld a,(D_MODE)
        or a
        jr z,.ff
        call stop
        endif
        call wait
        ret c
.ff:
        ld a,0FFh
        or a
        ret
.aligned:
        ; A block's header is a tone on a real tape, which TAPIN waits through,
        ; so a header at a multiple of 8 is skipped, as when a game reads on
        ; into the next block or past a side's end.
        ld a,(D_POS)
        and 7
        if MULTI
        jp nz,next_byte
        ; Each side has at least one padding byte. Its last aligned group
        ; cannot hold a full header. Probing all eight bytes could switch
        ; sides, which restoring D_POS alone would not undo.
        ld hl,(D_POS)
        ld de,8
        add hl,de
        ld a,(D_POS+2)
        adc a,0
        ld de,(D_S1END)
        or a
        sbc hl,de
        jr nz,.probe
        ld hl,D_S1END+2
        cp (hl)
        jp z,next_byte
.probe:
        else
        jr nz,next_byte
        endif
        ld hl,D_POS
        ld de,D_SAVE
        ld bc,3
        ldir
        ld hl,D_HEADER
        ld b,8
.header:
        push bc
        push hl
        call next_byte
        pop hl
        pop bc
        ; CTRL+STOP while the stopped manual tape waits: restore D_POS and
        ; return carry immediately without re-entering wait.
        jr c,.stop_c
        cp (hl)
        jr nz,.data
        inc hl
        djnz .header
        ; An empty 0-byte block immediately before padding must hit .pad.
        ld hl,D_POS
        ld de,D_S1REAL
        call lt24
        jr c,next_byte
        ld hl,D_POS
        ld de,D_S1END
        call lt24
        jr c,.pad
        jr next_byte            ; the byte after the header
.stop_c:
        ld hl,D_SAVE
        ld de,D_POS
        ld bc,3
        ldir
        scf
        ret
.data:
        ld hl,D_SAVE
        ld de,D_POS
        ld bc,3
        ldir
        endif
; Returns in A the byte at the tape position, and advances the position. The
; manual tape, when stopped, first waits for the player's key, and returns
; carry for CTRL+STOP without a byte. With a byte, it returns B = 0, as the
; BIOS's TAPIN does, whose bit loop ends in a DJNZ: Gauntlet's level loader
; adds BC to its sum after LD C,A. Every path of wrap ends in a DJNZ or an
; LDIR, in lt24, mark or to_side, and TAPIN's own return for side 1's padding
; comes after an LDIR.
next_byte:
        if !T0MODE
        ld a,(E_STOP)
        or a
        call nz,wait
        ret c
        endif
        ld hl,(D_POS+1)
        add hl,hl
        add hl,hl
        ld e,h
        ld d,0                  ; the segment's number in D_SEGS: position / 4000h
        ld hl,D_SEGS
        add hl,de
        ld b,(hl)               ; the byte's segment
        ld hl,(D_POS)
        ld a,h
        and 3Fh
        ld d,a
        ld e,l                  ; the byte's offset in its segment
        if T0MODE
        ; Through the borrowed page, without the stack, which that page can
        ; hold: D_PAGE keeps the game's slot register meanwhile, then holds
        ; the slot register's mask and bits that select DOS's mapper there,
        ; its mapper register's port, its first address's high byte, and the
        ; game's segment there.
        ld hl,D_PAGE
        in a,(0A8h)
        ld (hl),a
        inc hl
        and (hl)
        inc hl
        or (hl)
        out (0A8h),a
        inc hl
        ld c,(hl)
        inc hl
        ld a,(hl)
        or d
        ld d,a
        inc hl
        ld a,(hl)
        ex de,hl
        out (c),b
        ld e,(hl)
        out (c),a
        ld a,(D_PAGE)
        out (0A8h),a
        else
        ; Through the reader in page 3, in page 0.
        ex de,hl
        ld d,b
        ld a,(D_SEGS)
        ld b,a
        ld c,0FCh
        call reader
        endif
        push de
        ld hl,D_POS
        inc (hl)
        jr nz,.wrap
        inc hl
        inc (hl)
        jr nz,.wrap
        inc hl
        inc (hl)
.wrap:
        call wrap
        pop de
        ld a,e
        or a
        ret

; Flashes the screen in the border colour E for 0.1 second, counted by the
; VDP's frame flag in status register 0: it blanks the display, which then
; shows only the border. It then writes the game's registers 7 and 1 again.
; The VDP's registers cannot be read, so D_BORDER and D_SCREEN point to the
; game's values: RG7SAV and RG1SAV, or D_VDP7 and D_VDP1 for a game that does
; not keep them (docs/internals/service-and-resident.md, Tape service).
mark:
        in a,(99h)              ; also resets the VDP's register latch
        ld hl,(D_SCREEN)
        ld a,(hl)
        push af
        and 0BFh                ; bit 6 clear: the display blanked
        ld d,81h
        call vdp
        ld hl,(D_BORDER)
        ld a,(hl)
        push af
        and 0F0h                ; the text colour of screen 0
        or e
        ld d,87h
        call vdp
        ld a,(D_FRAMES)
        ld b,a
.frame:
        in a,(99h)
        rlca
        jr nc,.frame
        djnz .frame
        pop af
        ld d,87h
        call vdp
        pop af
        ld d,81h
; Writes A to the VDP register that D selects, as 80h plus its number.
vdp:
        out (99h),a
        ld a,d
        out (99h),a
        ret

; Returns rows 6 in C and 7 in A of the keyboard matrix, read through the PPI,
; and carry when CTRL+STOP is held.
keys:
        ld a,6
        call row
        ld c,a                  ; SHIFT CTRL GRAPH CAPS CODE ...
        ld a,7
        call row                ; ... STOP BS SELECT RETURN
        bit 1,c
        ret nz
        bit 4,a
        ret nz
        scf
        ret
row:
        ld b,a
        in a,(0AAh)
        and 0F0h
        or b
        out (0AAh),a
        in a,(0A9h)
        or a
        ret

        if MULTI
; The cached bounds describe the current side. Automatic scans skip
; alignment bytes, then advance. As with two sides, replay from side 2
; after the last side. check.tcl sees NC at .two only on the last side.
wrap:
        call on_side1
        ret c
        ld a,(D_MODE)
        or a
        jp nz,stop
        ld de,D_TOTAL
        call on_side1.pos
.two:
        jr c,advance
        ld a,1
        or a                    ; NZ keeps the one-side check inactive
.one:
        jr select_side
advance:
        ld a,(D_SIDE)
        inc a
; Select side A and cache its bounds. D_TABLE[A] holds three 24-bit
; positions (start, end of data, padded end) and the flash colour.
select_side:
        ld (D_SIDE),a
        ld l,a
        ld h,0
        add hl,hl
        ld d,h
        ld e,l
        add hl,hl
        add hl,hl
        add hl,de
        ld de,D_TABLE
        add hl,de
        ld de,D_POS
        ld bc,3
        ldir
        ld de,D_S1REAL
        ld c,3
        ldir
        ld de,D_S1END
        ld c,3
        ldir
        ld e,(hl)
        jp mark

; C holds row 6. Return the selected zero-based index or FFh for no command.
; Read row 8 only for shifted arrows, then leave the PPI on row 7.
navigate:
        bit 2,c
        jr nz,.code
        ld a,0
        bit 0,c
        ret nz
        ld a,(D_SIDE)
        ret
.code:
        ld a,1
        bit 4,c
        ret z
        bit 0,c
        jr nz,.none
        ld a,8
        call row
        and 90h
        ld d,a
        ld a,7
        call row
        ld a,d
        cp 80h
        jr z,.prev
        cp 10h
        jr nz,.none
        ld a,(D_SIDE)
        inc a
        ld hl,D_COUNT
        cp (hl)
        ret nz
        xor a
        ret
.prev:
        ld a,(D_SIDE)
        or a
        jr nz,.dec
        ld a,(D_COUNT)
.dec:
        dec a
        ret
.none:
        ld a,0FFh
        ret
        else
; After the position changed: at or past side 1's end without a side 2, side 1's
; start; at or past side 2's end, side 2's start. TAPION's rounding can pass
; a side's end, so the tests are not for equality. Side 2 starts at side 1's
; end, so a read that reaches it changes only D_SIDE. Each change shows the
; side's border colour. The two jumps at .one and .two are where the automatic
; tape leaves its last side's end: tools/tcl/check.tcl takes the jump at .one
; with Z, or the one at .two without carry, for a tape that the service has
; read to its end.
wrap:
        call on_side1
        ld a,0
        jr c,.side
        if !T0MODE
        ld a,(D_MODE)
        or a
        jp nz,wrap_manual
        endif
        ld a,(D_TWO)            ; 0 when the tape has no side 2
        or a
.one:
        jr z,side_a             ; past side 1's end without a side 2
        ld de,D_TOTAL
        call on_side1.pos
.two:
        jr nc,side_b.two        ; past side 2's end
        ld a,1
.side:
        ld hl,D_SIDE
        cp (hl)
        ret z
        ld (hl),a               ; side 1's end reached: side 2
        ld e,SIDE_B
        jp mark

; CODE: side 2's start, or side 1's without a side 2. GRAPH: side 1's start.
side_b:
        ld a,(D_TWO)
        or a
        jr z,side_a
.two:
        ld hl,D_S1END
        ld de,1*256+SIDE_B
        jr to_side
side_a:
        ld hl,D_START
        ld de,0*256+SIDE_A
; Moves the tape position to the 3 bytes at HL, which are on side 1 for D = 0
; and on side 2 for D = 1, and shows the border colour E.
to_side:
        ld a,d
        ld (D_SIDE),a
        push de
        ld de,D_POS
        ld bc,3
        ldir
        pop de
        jp mark

        endif
; Carry when the position precedes the cached end (or the limit at DE).
on_side1:
        ld de,D_S1END
.pos:
        ld hl,D_POS
; Returns carry when the 3 bytes at HL are below those at DE: (HL) minus (DE),
; byte by byte with the borrow.
lt24:
        or a
        ld b,3
.byte:
        ld a,(de)
        ld c,a
        ld a,(hl)
        sbc a,c
        inc hl
        inc de
        djnz .byte
        ret

        if !T0MODE
        if !MULTI
; The manual tape stops at the last side's end, and at side 1's end until
; RETURN goes on to side 2 (docs/internals/service-and-resident.md, The manual tape).
wrap_manual:
        ld de,D_TOTAL
        call on_side1.pos
        jr nc,stop              ; at or past the tape's end
        ld a,(D_SIDE)
        or a
        ret nz                  ; on side 2
        endif
stop:
        ld a,1
        ld (E_STOP),a
        ret

; For the manual tape: keeps HL, where the read starts, and the read's stack
; pointer, so that wait can start the read again. Returns NZ for the manual
; tape and Z for the automatic tape.
manual:
        ld a,(D_MODE)
        or a
        ret z
        ld (again),hl
        pop hl
        ld (again_sp),sp
        jp (hl)

; Wait for RETURN or a side selection and its release. RETURN plays on.
; Selecting a side restarts the pending read at its beginning. CTRL+STOP
; returns carry with the tape still stopped. Automatic mode returns at once.
wait:
        ld a,(D_MODE)
        or a
        ret z
.key:
        call keys
        ret c                   ; CTRL+STOP
        if MULTI
        ld e,a
        call navigate
        cp 0FFh
        jr nz,.selected
        bit 7,e
        else
        bit 2,c
        jr z,.graph
        bit 4,c
        jr z,.code
        bit 7,a
        endif
        jr nz,.key              ; wait for RETURN
        ld de,D_TOTAL
        call on_side1.pos
        jr nc,.key              ; the tape holds nothing more
        call release
        if MULTI
        ret c
        endif
        call on_side1
        jr c,.flash
        if MULTI
        call advance
        jr .play
        else
        ld hl,D_SIDE
        ld a,(hl)
        or a
        jr nz,.flash
        inc (hl)
        endif
.flash:
        ld e,PLAY
        call mark
        jr .play
        if MULTI
.selected:
        ld d,a
        call release
        ret c
        ld a,d
        call select_side
        else
.graph:
        call release
        call side_a
        jr .again
.code:
        call release
        call side_b
.again:
        endif
        xor a
        ld (E_STOP),a
        ld sp,(again_sp)
        ld hl,(again)
        jp (hl)
.play:
        xor a
        ld (E_STOP),a
        ret

; Preserve the choice in D until the keys are released.
release:
        call keys
        if MULTI
        ret c
        endif
        bit 2,c
        jr z,release
        bit 4,c
        jr z,release
        bit 7,a
        jr z,release
        if MULTI
        ld a,8
        call row
        and 90h
        ld e,a
        ld a,7
        call row
        ld a,e
        cp 90h
        jr nz,release
        endif
        ret
        endif
