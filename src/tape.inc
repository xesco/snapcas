;; The tape service's data and routines (docs/internals/service-and-resident.md, Tape service), which
;; service.asm assembles twice: in the code segment, which runs in page 0 and
;; reads the tape through the reader in page 3, and in T0 for the mode without
;; a part in page 3 (T0MODE), which reads the tape through a borrowed page 1 or
;; 2. The module that includes this file sets T0MODE. The second copy is in
;; the module t0m, so its labels are t0m.D_POS, t0m.tapion and so on.
;; The code segment uses a table of one to four sides. The compact T0
;; service keeps its own one- or two-side layout.
;;
;; TAPION and TAPIN behave as the BIOS's: carry clear on success, set when
;; CTRL+STOP is held, and they run with interrupts off, as the BIOS's do.

; The data, at the start of each copy (FORMATS.md, The code segment). build.py
; fills in each field by its name, except where the restorer does, and a
; position counts bytes from the start of the first tape segment.
D_POS:    ds 3,0        ; the tape position at the snapshot
D_S1END:  ds 3,0        ; padded end of the current side (side 1 in T0)
D_TOTAL:  ds 3,0        ; end of the last side
D_START:  ds 3,0        ; side 1's start
D_HEADER: db 1Fh,0A6h,0DEh,0BAh,0CCh,13h,7Dh,74h  ; the CAS header (FORMATS.md, CAS data)
; restorer: the tape's segments in order, the code segment first.
        if T0MODE
D_SEGS:   ds T_SEGS_MAX,0
; The borrowed page (docs/internals/service-and-resident.md, Without a part in page 3). next_byte reads
; these three bytes in order. To save space, the remaining page settings,
; flash parameters and side fields are operands in the T0 routines below.
D_PAGE:   db 0          ; the game's slot register while TAPIN borrows the page
D_PAGE_MASK: db 0       ; the slot register's mask that clears the page's bits
D_PAGE_SLOT: db 0       ; restorer: DOS's mapper's slot in the page's bits
D_VDP7:   db 0
D_VDP1:   db 0
        else
D_SEGS:   ds SEGS_MAX,0
D_MODE:   db 0          ; restorer: 1 for the manual tape of /M, 0 for the
                        ; automatic tape (docs/internals/service-and-resident.md, The manual tape)
; The flash's data (mark).
D_BORDER: dw 0          ; where the game's VDP register 7 is: RG7SAV or D_VDP7
D_FRAMES: db 0          ; the frames in 0.1 second
D_VDP7:   db 0          ; the snapshot's VDP register 7
D_SIDE:   db 0          ; zero-based index of the selected side
D_SCREEN: dw 0          ; where the game's VDP register 1 is: RG1SAV or D_VDP1
D_VDP1:   db 0          ; the snapshot's VDP register 1
D_COUNT:  db 0          ; number of side records at D_TABLE
D_SAVE:   ds 3,0        ; TAPIN's position while it looks for a header
D_S1REAL: ds 3,0        ; current side end before padding
again:    dw 0          ; where the manual tape's read starts again
again_sp: dw 0          ; that read's stack pointer
        endif

; The colours of the flash after navigation and RETURN, and when the position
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
        call navigate
        cp 0FFh
        jr z,.search
        ld d,a
        call release
        ret c
        ld a,d
        call select_side
        else
        ; Save the requested side in D while the keys are held.
        ld a,(D_SIDE)
        ld d,a
        bit 0,c
        jr nz,.graph
        call arrows
        jp pe,.search           ; neither arrow or both
        ld a,(D_TWO)
        or a
        jr z,.search
        xor d
        ld d,a
        jr .release
.graph:
        bit 2,c
        jr nz,.search
.release:
        call keys
        ret c
        bit 2,c
        jr z,.release
        call arrows
        cp 90h
        jr nz,.release
        ld a,d
        call select_side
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
        ret                     ; the last CP already cleared carry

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
        jr c,.pad
        ; CTRL+STOP may have interrupted a manual turn at the padded end.
        ; Finish the turn before saving the position for the header probe.
        call wait
        ret c
        jr .aligned
.pad:
        ld hl,D_S1END
        ld de,D_POS
        ld bc,3
        ldir
        call wrap
        call wait
        ret c
        ld a,0FFh
        or a
        ret
.aligned:
        ; A block's header is a tone on a real tape, which TAPIN waits through,
        ; so a header at a multiple of 8 is skipped, as when a game reads on
        ; into the next block or past a side's end.
        ld a,(D_POS)
        and 7
        jp nz,next_byte
        ; Probing the last aligned group could turn the tape, which
        ; restoring D_POS alone would not undo. A header there cannot
        ; have any data bytes after it on this side.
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
; LDIR, in lt24, mark or to_side, and TAPIN's own return for padding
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
        ; hold: D_PAGE keeps the game's slot register meanwhile, followed by
        ; the mask and bits that select DOS's mapper there.
        ld hl,D_PAGE
        in a,(0A8h)
        ld (hl),a
        inc hl
        and (hl)
        inc hl
        or (hl)
        out (0A8h),a
        ld c,0
D_PAGE_PORT equ $-1
        ld a,0
D_PAGE_HIGH equ $-1
        or d
        ld d,a
D_PAGE_BANK equ $
        ld a,0                  ; restorer: IN A,(FDh/FEh) when readable
D_PAGE_SEG equ $-1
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
        if T0MODE
        ld a,(0)
D_SCREEN equ $-2
        else
        ld hl,(D_SCREEN)
        ld a,(hl)
        endif
        push af
        and 0BFh                ; bit 6 clear: the display blanked
        ld d,81h
        call vdp
        if T0MODE
        ld a,(0)
D_BORDER equ $-2
        else
        ld hl,(D_BORDER)
        ld a,(hl)
        endif
        push af
        and 0F0h                ; the text colour of screen 0
        or e
        ld d,87h
        call vdp
        if T0MODE
        ld b,0
D_FRAMES equ $-1
        else
        ld a,(D_FRAMES)
        ld b,a
        endif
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

        if T0MODE
arrows:
        ld a,8
        call row
        and 90h
        ret

; T0 advances one byte at a time. At either boundary a two-sided
; tape goes to side 2, and a single-sided tape goes back to side 1.
wrap:
        ld de,D_S1END
        ld a,0
D_SIDE equ $-1
        or a
        jr z,.check
        assert high D_S1END = high D_TOTAL
        ld e,low D_TOTAL
.check:
        ld hl,D_POS
        ld b,3
.byte:
        ld a,(de)
        ld c,a
        ld a,(hl)
        sbc a,c
        inc hl
        inc de
        djnz .byte
        ret c
        ld a,0
D_TWO equ $-1
select_side:
        or a
        jr z,side_a
side_b:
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

        else
; The cached bounds describe the current side. Automatic scans skip
; alignment bytes, then advance. As with two sides, replay from side 2
; after the last side. check.tcl sees NC at .two only on the last side.
wrap:
        call before_end
        ret c
        ld a,(D_MODE)
        or a
        jp nz,stop
        ld a,(D_COUNT)
        dec a
.one:
        jr z,select_side        ; replay the only side
        ld de,D_TOTAL
        call before_end.pos
.two:
        jr c,advance
        ld a,1                  ; skip the master after the last side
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

; Carry when the position precedes the cached end (or the limit at DE).
before_end:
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

; C holds row 6. Return the selected zero-based index or FFh for no command.
; Leave row 7 selected and preserve E (RETURN in the manual wait loop).
navigate:
        bit 0,c
        jr z,.shift
        bit 2,c
        jr nz,.none
        ld a,(D_SIDE)
        ret
.shift:
        ld a,(D_COUNT)
        dec a
        jr z,.none
        call arrows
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

arrows:
        ld a,8
        call row
        and 90h
        push af
        ld a,7
        call row
        pop af
        ret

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
        ld e,a
        call navigate
        cp 0FFh
        jr nz,.selected
        bit 7,e
        jr nz,.key              ; wait for RETURN
        ld de,D_TOTAL
        call before_end.pos
        jr nc,.key              ; the tape holds nothing more
        call release
        ret c
        call before_end
        jr c,.flash
        call advance
        jr .play
.flash:
        ld e,PLAY
        call mark
        jr .play
.selected:
        ld d,a
        call release
        ret c
        ld a,d
        call select_side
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
        ret c
        bit 2,c
        jr z,release
        bit 7,a
        jr z,release
        call arrows
        cp 90h
        jr nz,release
        ret
        endif
