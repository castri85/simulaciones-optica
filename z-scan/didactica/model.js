'use strict';
((root) => {
  const S = 0.25, apertureRadius = 16, contrast = 1;
  const incident = x => 1 / (1 + x * x);
  // Reference phase is 0.10 rad, reaching 0.50 rad at the maximum intensity.
  function refraction(x, sign, visibility = 1) {
    return 1 + 4 * 0.10 * visibility * sign * x / ((1 + x * x) * (9 + x * x));
  }
  const width = ratio => apertureRadius * Math.sqrt(-2 / Math.log1p(-S * ratio));
  // In the schematic, the original aperture has a physical diameter of 1 mm.
  const referenceApertureDiameterMM = 1;
  const referenceBeamRadiusMM = width(1) * referenceApertureDiameterMM / (2 * apertureRadius);
  const collectionRadius = diameterMM => apertureRadius * diameterMM / referenceApertureDiameterMM;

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

  // Positive half of the 16-point Gauss-Hermite rule; weights sum to one.
  const pulse = [
    [0.9279365859867491, 0.5731370424760243],
    [0.5080125699827316, 0.3166767455018993],
    [0.1488057321172998, 0.09456950470802807],
    [0.022159779633593852, 0.014533875202369486],
    [0.0015289937669035998, 0.0010519698531478187],
    [4.13547332445295e-5, 3.060006432497463e-5],
    [3.1439141321344694e-7, 2.6189464325736374e-7],
    [2.8336852952828624e-10, 2.995629446323663e-10]
  ];
  const timeSamples = options => options.pulsed ? pulse : [[1,1]];
  const atTime = (o,t) => ({...o,intensity:(o.intensity??1)*t});
  function packetTransmission(u,x,o) {
    return timeSamples(o).reduce((sum,[t,w])=>sum+w*radialTransmission(u,x,atTime(o,t)),0);
  }
  // Bessel J0, rational/asymptotic approximation (Numerical Recipes).
  function j0(x) {
    const ax=Math.abs(x);
    if(ax<8) {
      const y=x*x;
      return (57568490574+y*(-13362590354+y*(651619640.7+y*(-11214424.18+y*(77392.33017+y*(-184.9052456)))))) /
        (57568490411+y*(1029532985+y*(9494680.718+y*(59272.64853+y*(267.8532712+y)))));
    }
    const z=8/ax,y=z*z,xx=ax-0.785398164;
    return Math.sqrt(0.636619772/ax)*(Math.cos(xx)*(1+y*(-0.001098628627+y*(0.00002734510407+y*(-0.000002073370639+y*0.0000002093887211))))-z*Math.sin(xx)*(-0.01562499995+y*(0.0001430488765+y*(-0.000006911147651+y*(0.0000007621095161-y*0.0000000934945152)))));
  }
  function phaseAt(eta,o,transmission) {
    const phi=(o.sign??1)*(o.phase??0.10)*(o.visibility??1);
    if(!phi||!eta)return 0;
    const a=o.opticalDepth||0;
    if(o.saturation&&a) {
      const s=(o.saturationRatio||0)*(o.visibility??1)*eta;
      return phi*eta*((1-transmission)+s*(1-transmission*transmission)/2)/(-Math.expm1(-a));
    }
    const p=(o.order||1)-1;
    const q=p?(Math.pow(1-(o.loss??.55),-p)-1)*(o.visibility??1)*eta**p:0;
    if(!q)return phi*eta;
    if(!a&&p===1)return phi*eta*Math.log1p(q)/q;
    // Integrate I along the thin sample, normalized by the linear effective length.
    const integral=integrate(s=>{
      const f=a?-Math.expm1(-p*a*s)/-Math.expm1(-p*a):s;
      return Math.exp(-a*s)*Math.pow(1+q*f,-1/p);
    },1,24);
    return phi*eta*integral/(a?-Math.expm1(-a)/a:1);
  }
  // rho is detector radius in units of the linear far-field Gaussian radius.
  // v is sample radius in units of w(z); incident field exp[(-1+i*x)*v²].
  function farField(x,o,rhoMax,profile=false) {
    const n= Math.max(128, 2*Math.ceil((64+14*Math.abs(x)+10*rhoMax*Math.sqrt(1+x*x))/2));
    const h=4.5/n, scale=2*Math.sqrt(1+x*x);
    const m=profile?96:40;
    const real=[],imag=[],weights=[];
    const times=timeSamples(o),linearAmplitude=Math.exp(-(o.opticalDepth||0)/2);
    for(const [t,w] of times) {
      const local=atTime(o,t), re=new Float64Array(n+1),im=new Float64Array(n+1);
      for(let i=0;i<=n;i++) {
        const v=i*h,g=Math.exp(-2*v*v), eta=incident(x)*g*(local.intensity??1);
        const tr=radialTransmission(1-g,x,local);
        const base=x*v*v,arg=base+phaseAt(eta,local,tr);
        const amp=Math.exp(-v*v)*v*h/3*(i===0||i===n?1:i%2?4:2);
        // Propagate only the nonlinear perturbation and add the exact linear Gaussian.
        re[i]=amp*(Math.sqrt(tr)*Math.cos(arg)-linearAmplitude*Math.cos(base));
        im[i]=amp*(Math.sqrt(tr)*Math.sin(arg)-linearAmplitude*Math.sin(base));
      }
      real.push(re);imag.push(im);weights.push(w);
    }
    let flux=0;const samples=[];
    for(let j=0;j<=m;j++) {
      const rho=rhoMax*j/m,k=scale*rho;
      const re=new Float64Array(times.length),im=new Float64Array(times.length);
      const baseAmplitude=linearAmplitude*Math.exp(-rho*rho)/(2*Math.sqrt(1+x*x));
      const basePhase=Math.atan(x)-x*rho*rho;
      re.fill(baseAmplitude*Math.cos(basePhase));im.fill(baseAmplitude*Math.sin(basePhase));
      for(let i=1;i<=n;i++) {
        const b=j0(k*i*h);
        for(let t=0;t<times.length;t++){re[t]+=real[t][i]*b;im[t]+=imag[t][i]*b;}
      }
      let intensity=0;
      for(let t=0;t<times.length;t++) intensity+=weights[t]*(re[t]*re[t]+im[t]*im[t]);
      intensity*=4*(1+x*x);
      flux+=(j===0||j===m?1:j%2?4:2)*intensity*rho;
      if(profile)samples.push(intensity);
    }
    return {flux:flux*4*rhoMax/(3*m),samples};
  }

  function response(x, options) {
    const {sign = 1, order = 0, loss = 0.55, visibility = 1, aperture = 'closed', intensity = 1, radius = apertureRadius, phase = 0.10} = options;
    const baseline = -Math.expm1(-2 * (radius / width(1)) ** 2);
    const absorptionScale = visibility * intensity ** Math.max(0, order - 1);
    const local = u => packetTransmission(u, x, options);
    const referenceTransmission = Math.exp(-(options.opticalDepth || 0));
    const attenuated = (order && loss) || options.opticalDepth > 0;
    const openFlux = attenuated ? adaptiveIntegral(local, 1) : 1;
    const nonlinear=(sign&&phase&&visibility)||(order&&loss&&visibility)||(options.saturation&&options.saturationRatio&&visibility);
    const closedFlux = aperture==='open'?openFlux:!nonlinear||Math.abs(x)>100
      ? baseline*openFlux
      : Math.min(openFlux, Math.max(0, farField(x,options,radius/width(1)).flux));
    const acceptance=closedFlux/openFlux;
    const fraction=Math.min(1-1e-12,Math.max(1e-12,acceptance));
    const equivalentWidth=radius*Math.sqrt(-2/Math.log1p(-fraction));
    const ratio=aperture==='open'?1:
      -Math.expm1(-2*(apertureRadius/equivalentWidth)**2)/S;
    const flux = aperture === 'open' ? openFlux : closedFlux;
    return {referenceTransmission, baseline, absorptionScale, ratio, acceptance, openFlux, closedFlux, flux,
      transmission: flux / ((aperture === 'open' ? 1 : baseline) * referenceTransmission)};
  }

  // Closed signal divided by the simultaneously calculated normalized OA signal.
  // OA itself remains normalized to its linear reference.
  function displayedTransmission(result, aperture, view = 'ratio') {
    return aperture === 'open' || view === 'ca' ? result.transmission
      : result.openFlux > 0 && result.baseline > 0
        ? result.closedFlux / (result.baseline * result.openFlux)
        : NaN;
  }

  // Independent irrational sequences avoid radial/angular/absorption correlation.
  function packet(id) {
    const u = (0.5 + id * 0.618033988749895) % 1;
    return {u, radial: Math.sqrt(-Math.log(1 - u) / 2),
      angle: 2 * Math.PI * ((id * 0.414213562373095) % 1),
      absorptionDraw: (0.37 + id * 0.732050807568877) % 1,
      collectionDraw: (0.19 + id * 0.7548776662466927) % 1};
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

  const model = {S, apertureRadius, contrast, referenceApertureDiameterMM, referenceBeamRadiusMM, collectionRadius, radialTransmission, packetTransmission, farField, saturableTransmission, derive, incident, refraction, width, survival, integrate, response, displayedTransmission, packet};
  if (typeof module !== 'undefined' && module.exports) module.exports = model;
  else root.ZScanModel = model;
})(typeof globalThis !== 'undefined' ? globalThis : this);
