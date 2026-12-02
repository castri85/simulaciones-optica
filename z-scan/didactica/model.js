'use strict';
((root) => {
  const S = 0.25, apertureRadius = 16, contrast = 1;
  const incident = x => 1 / (1 + x * x);
  // Reference phase is 0.10 rad, reaching 0.50 rad at the maximum intensity.
  function refraction(x, sign, visibility = 1) {
    return 1 + 4 * 0.10 * visibility * sign * x / ((1 + x * x) * (9 + x * x));
  }
  const width = ratio => apertureRadius * Math.sqrt(-2 / Math.log1p(-S * ratio));

  // u is the cumulative radial power coordinate of the incident Gaussian.
  function survival(u, x, order, loss, visibility = 1) {
    if (!order || !loss || !visibility) return 1;
    const p = order - 1;
    const q = (Math.pow(1 - loss, -p) - 1) * visibility;
    return Math.pow(1 + q * Math.pow(incident(x) * (1 - u), p), -1 / p);
  }

  function integrate(fn, upper = 1, steps = 96) {
    const h = upper / steps;
    let sum = fn(0) + fn(upper);
    for (let i = 1; i < steps; i++) sum += (i % 2 ? 4 : 2) * fn(i * h);
    return sum * h / 3;
  }

  function adaptiveIntegral(fn, upper) {
    const simpson = (a, b, fa, fm, fb) => (b - a) * (fa + 4 * fm + fb) / 6;
    function refine(a, b, fa, fm, fb, whole, tolerance, depth) {
      const mid = (a + b) / 2;
      const fl = fn((a + mid) / 2), fr = fn((mid + b) / 2);
      const left = simpson(a, mid, fa, fl, fm);
      const right = simpson(mid, b, fm, fr, fb);
      const error = left + right - whole;
      if (!depth || Math.abs(error) <= 15 * tolerance) return left + right + error / 15;
      return refine(a, mid, fa, fl, fm, left, tolerance / 2, depth - 1)
        + refine(mid, b, fm, fr, fb, right, tolerance / 2, depth - 1);
    }
    const fa = fn(0), fm = fn(upper / 2), fb = fn(upper);
    return refine(0, upper, fa, fm, fb, simpson(0, upper, fa, fm, fb), 1e-8, 24);
  }

  // Exact local propagation through a homogeneous saturable absorber:
  // log(t) + s(t - 1) = -alpha0 L, where s = Iin / Isat.
  function saturableTransmission(s, opticalDepth) {
    const baseline = Math.exp(-opticalDepth);
    if (s === 0 || opticalDepth === 0) return baseline;
    let transmission = Math.exp(-opticalDepth / (1 + s));
    for (let i = 0; i < 10; i++) {
      const residual = Math.log(transmission) + s * (transmission - 1) + opticalDepth;
      transmission -= residual / (1 / transmission + s);
      transmission = Math.max(baseline, Math.min(1, transmission));
    }
    return transmission;
  }

  function radialTransmission(u, x, options) {
    const {order = 0, loss = 0.55, visibility = 1, intensity = 1,
      opticalDepth = 0, saturation = false, saturationRatio = 0} = options;
    if (saturation) {
      const localIntensity = saturationRatio * visibility * intensity * incident(x) * (1 - u);
      return saturableTransmission(localIntensity, opticalDepth);
    }
    const scale = visibility * intensity ** Math.max(0, order - 1);
    return Math.exp(-opticalDepth) * survival(u, x, order, loss, scale);
  }

  function response(x, options) {
    const {sign = 1, order = 0, loss = 0.55, visibility = 1, aperture = 'closed', intensity = 1, radius = apertureRadius, phase = 0.10} = options;
    const ratio = refraction(x, sign, visibility * intensity * phase / 0.10);
    const baseline = -Math.expm1(-2 * (radius / width(1)) ** 2);
    const acceptance = -Math.expm1(-2 * (radius / width(ratio)) ** 2);
    const absorptionScale = visibility * intensity ** Math.max(0, order - 1);
    const local = u => radialTransmission(u, x, options);
    const referenceTransmission = Math.exp(-(options.opticalDepth || 0));
    const attenuated = (order && loss) || options.opticalDepth > 0;
    const openFlux = attenuated ? adaptiveIntegral(local, 1) : 1;
    const closedFlux = attenuated ? adaptiveIntegral(local, acceptance) : acceptance;
    const flux = aperture === 'open' ? openFlux : closedFlux;
    return {referenceTransmission, baseline, absorptionScale, ratio, acceptance, openFlux, closedFlux, flux,
      transmission: flux / ((aperture === 'open' ? 1 : baseline) * referenceTransmission)};
  }

  // Independent irrational sequences avoid radial/angular/absorption correlation.
  function packet(id) {
    const u = (0.5 + id * 0.618033988749895) % 1;
    return {u, radial: Math.sqrt(-Math.log(1 - u) / 2),
      angle: 2 * Math.PI * ((id * 0.414213562373095) % 1),
      absorptionDraw: (0.37 + id * 0.732050807568877) % 1};
  }

  function derive(parameters, order, sign, multiplier = 1) {
    const wavelength = parameters.wavelength * 1e-9;
    const waist = parameters.waist * 1e-6;
    const length = parameters.length * 1e-3;
    const alpha = parameters.alpha * 100;
    const intensity = 2 * parameters.power * 1000 * multiplier / (Math.PI * waist ** 2);
    const rayleigh = Math.PI * waist ** 2 / wavelength;
    const effective = rate => rate === 0 ? length : -Math.expm1(-rate * length) / rate;
    const effectiveLength = effective(alpha);
    const phase = 2 * Math.PI / wavelength * parameters.n2 * 1e-18 * intensity * effectiveLength;
    const exponent = Math.max(1, order - 1);
    const coefficient = parameters.beta * Math.pow(0.01, 2 * order - 3) / Math.pow(1e9, order - 1);
    const q = order ? exponent * coefficient * effective(exponent * alpha) * intensity ** exponent : 0;
    const loss = order ? -Math.expm1(-Math.log1p(q) / exponent) : 0;
    const apertureWidth = waist * Math.sqrt(1 + (parameters.distance * 1e-3 / rayleigh) ** 2);
    const radius = width(1) * parameters.aperture / (apertureWidth * 1000);
    return {intensity, rayleigh, effectiveLength, phase: phase * sign, loss, radius,
      linearTransmission: Math.exp(-alpha * length), thinRatio: length / rayleigh};
  }

  const model = {S, apertureRadius, contrast, radialTransmission, saturableTransmission, derive, incident, refraction, width, survival, integrate, response, packet};
  if (typeof module !== 'undefined' && module.exports) module.exports = model;
  else root.ZScanModel = model;
})(typeof globalThis !== 'undefined' ? globalThis : this);
