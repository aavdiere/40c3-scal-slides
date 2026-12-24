# NanoVNA filter measurement

Band-pass filter (passband around 1.4 GHz) on a NanoVNA-F V2 (fw 0.6.0), 1.1 to 1.7 GHz,
201 points, the same sweep as the FieldFox demo. Measured on 2026-12-24.

- `filter-corrected.s2p`: corrected on the host with error terms from a calibration with the
  Keysight N4691-60006 ECal, made by `stm-scal/tools/nanovna_cal.py cal`:
  open/short/load on NanoVNA CH0, thru to CH1 (one-path 2-port, standard data from the ECal
  EEPROM).
- `filter-uncorrected.s2p`: the same sweep without correction (NanoVNA `cal off`).
- `filter-simulated.s2p`: ADS Momentum EM simulation of the hairpin filter with er = 3.48 and
  reduced copper roughness (`fig/hairpin-momentum-2.s2p` of the filter design lecture). The slide
  rotates its S11 by -80 degrees, to account for the different reference planes.

The NanoVNA only measures S11 and S21. Both measured files assume a reciprocal, symmetric filter:
S12 = S21 and S22 = S11 (`nanovna_cal.py measure --symmetric`).

    stm-scal/tools/nanovna_cal.py measure nano-ecal.npz --symmetric \
        -o filter-corrected.s2p --raw filter-uncorrected.s2p
