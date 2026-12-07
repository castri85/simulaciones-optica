# Z-scan | Sergio C.

Open **Z-scan.html** in a browser. The file works offline and includes all scripts, styling and native MathML equations. Editable sources start at **index.html**.

## Independent selections

- **Detection** selects Open aperture or Closed aperture. In closed mode, **Collection aperture · diameter** is adjustable from 0.10 to 4.00 mm. The schematic keeps the reference Gaussian radius at the aperture plane fixed to 1.318 mm, so a diameter of 1.00 mm reproduces the original reference collection S = 0.25. Open mode collects the whole beam and disables the diameter control.
- **Nonlinear refraction · n₂** selects positive, negative or zero Kerr refraction.
- **Absorption** selects None, Linear absorption, 2PA, 3PA, 4PA or Saturable absorption.

Changing one menu leaves the others unchanged. Absorption can be examined in either detection geometry and with any refractive sign. In the thin-sample radial model, the fully collected open signal is independent of the sign of n₂. Closed detection combines radial attenuation and refractive redistribution.

**Refraction / linear / SA strength** scales the phase parameter from 0 to 0.50 rad. Linear absorption uses αL = 0.7 times this strength. Saturable absorption uses fixed α₀L = 0.7 and I₀/Isat = 5 times strength. **Multiphoton absorption strength** independently sets the focal on-axis peak-intensity loss from 0 to 80% for 2PA, 3PA or 4PA. This is a local peak-intensity loss, not the total pulse-energy loss measured by the detector. It changes the absorption coefficient independently of the phase parameter, while the actual accumulated phase can still change because absorption reduces intensity inside the sample. These are teaching controls rather than a fit of independently measured material coefficients.

**Rayleigh length** spans 0.5–3 mm and changes horizontal width at fixed effective interaction. **Scan range** accepts start and end positions from −20 to +20 mm, with a minimum span of 0.1 mm. Enter both values and select Apply. The animation, chart and exported positions use this range; previously kept curves retain their original z positions.

For a circular aperture of radius a = diameter/2 and a reference Gaussian beam radius w_A, the low-intensity collection is S = 1 − exp(−2a²/w_A²). Changing the diameter alone does not change the sample illumination or total sample transmission. The accepted radial domain, normalized closed-aperture signal, aperture drawing and packet collection all use the selected radius. The reference and absolute detected fractions are displayed alongside the slider. As the diameter becomes large compared with w_A, the closed trace approaches open detection. The aperture-plane scale is illustrative.

## Demonstrations

For a single central peak, select **Open aperture**, **n₂ = 0** and **Saturable absorption**. More light is transmitted near focus because the absorption coefficient falls as intensity increases. Absolute transmitted power remains below incident power; the normalized trace rises above the low-intensity reference.

For a central valley, select Open aperture and 2PA, 3PA or 4PA. Nonlinear loss grows near focus. Switching n₂ sign leaves that open trace unchanged in this approximation.

For a flat normalized trace with fewer transmitted packets, select Open aperture and Linear absorption. Linear attenuation is independent of sample position and is removed by the reference normalization.

For combined asymmetric traces, select Closed aperture, either nonzero n₂ sign and a nonlinear absorption mechanism.

## Model and particles

Each packet is a sample of incident radial power, not a literal trajectory of an individual photon. Packets absorbed at the sample disappear downstream. The acceptance probability at the circular aperture uses full radial coordinates. The same radial transmission drives packets, transverse intensity and integrated detector power. The live readout separates transmitted and absorbed percentages.

Multiphoton propagation follows dI/dℓ = −βₘIᵐ with the integrated local solution in model.js. Saturable propagation uses α(I) = α₀/(1+I/Isat). For input saturation s = Iin/Isat and local transmission t, its exact homogeneous-medium relation is

    log(t) + s(t−1) = −α₀L.

The numerical solver keeps exp(−α₀L) ≤ t ≤ 1. Adaptive Gaussian radial integration gives open power. Closed power is calculated from a far-field Hankel transform integrated over the finite aperture, with Gaussian temporal pulse quadrature. In closed-aperture mode, the graph selector chooses normalized CA or CA/OA; open-aperture mode displays normalized OA. Saved curves retain the selected quantity, and the CSV retains both components and the displayed quantity.

The Kerr phase remains within the small-phase interval. The model assumes a thin sample, paraxial propagation and instantaneous nonlinearities. The beam envelope and packets are illustrative, while the detector profile is calculated in the far field. Excited-state absorption, thermal and carrier dynamics are excluded.

## Files and checks

Source files are index.html, styles.css, app.js and model.js. Run **node build.cjs** to regenerate the standalone Z-scan.html after editing. Run **node validar-modelo.cjs** for packet, normalization, saturation and dimensional-conversion tests. The original dimensional model API remains available for callers.

Created by Sergio C. with AI assistance using OpenAI GPT-6.1 Sol, with an earlier physics review using GPT-6 Astra.

References: [Sheik-Bahae et al. (1990)](https://doi.org/10.1109/3.53394), [Polyakov et al. (2004)](https://doi.org/10.1103/PhysRevB.69.115421).
Changing a menu while paused before the scan previews the complete trace. Play from the completed-trace view restarts the full animation.
