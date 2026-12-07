'use strict';
const assert=require('node:assert/strict');
const M=require('./model.js');
const N=120000, packets=Array.from({length:N},(_,id)=>M.packet(id));
let maxError=0,cases=0;
for(const order of [0,2,3,4]) for(const sign of [-1,0,1]) for(const aperture of ['open','closed']) for(const x of [-4,-.858,0,.858,4]) {
  const options={order,sign,aperture,loss:.55};
  const r=M.response(x,options);
  let accepted=0;
  for(const p of packets) if(p.absorptionDraw<M.packetTransmission(p.u,x,options) && (aperture==='open'||p.collectionDraw<r.acceptance)) accepted++;
  const measured=accepted/N, error=Math.abs(measured-r.flux);
  maxError=Math.max(maxError,error);cases++;
  assert.ok(error<.002,`Packet flux mismatch: ${JSON.stringify({options,x,measured,predicted:r.flux})}`);
  assert.ok(r.flux>=0&&r.flux<=1);
  assert.ok(r.closedFlux<=r.openFlux+1e-12);
  if(aperture==='open'&&order===0)assert.equal(r.transmission,1);
  if(order) {
    assert.ok(Math.abs(M.response(x,options).openFlux-M.response(-x,options).openFlux)<1e-12);
    assert.ok(M.survival(0,x,order,.55)<=M.survival(.9,x,order,.55));
  }
}
for(const order of [2,3,4]) {
  assert.ok(Math.abs(M.survival(0,0,order,.55)-.45)<1e-12);
  for(const loss of [.2,.55,.8]) {
    const numerical=M.integrate(u=>M.survival(u,0,order,loss),1,20000);
    assert.ok(Math.abs(M.response(0,{order,loss,aperture:'open'}).flux-numerical)<.00001);
  }
  for(const visibility of [0,.3,1]) {
    const r=M.response(0,{order,visibility,aperture:'open'});
    assert.ok(r.flux>0&&r.flux<=1);
    if(!visibility)assert.equal(r.flux,1);
  }
}
// Independent analytic Gaussian-power integral for two-photon absorption.
const q=1/.45-1;
assert.ok(Math.abs(M.response(0,{order:2,loss:.55,aperture:'open'}).flux-Math.log1p(q)/q)<1e-8);
assert.equal(M.incident(0),1);assert.equal(M.incident(4),1/17);
for(const sign of [-1,0,1])assert.ok(Math.abs(M.response(-.858,{sign}).transmission-M.response(.858,{sign:-sign}).transmission)<1e-12);
console.log(`PASS: ${cases} cases × ${N.toLocaleString('en-US')} packets; maximum flux error ${(100*maxError).toFixed(3)} percentage points.`);
console.log('PASS: analytic 2PA integral, quadrature convergence, central loss, symmetry and power bounds.');
const referenceParameters = {
  power:100, waist:20, wavelength:800, n2:1, length:0.1,
  alpha:0, distance:100, aperture:0.5, beta:1
};
const physicalReference = M.derive(referenceParameters,2,1);
assert.ok(Math.abs(physicalReference.phase-0.125)<1e-12);
assert.ok(Math.abs(physicalReference.effectiveLength-0.0001)<1e-15);
const twicePower=M.derive({...referenceParameters,power:200},2,1);
assert.ok(Math.abs(twicePower.phase/physicalReference.phase-2)<1e-12);
const twiceWaist=M.derive({...referenceParameters,waist:40},2,1);
assert.ok(Math.abs(twiceWaist.intensity/physicalReference.intensity-0.25)<1e-12);
assert.ok(Math.abs(twiceWaist.rayleigh/physicalReference.rayleigh-4)<1e-12);
for(const order of [2,3,4]) {
  const actual=M.derive({...referenceParameters,alpha:3},order,1);
  const exponent=order-1, localIntensity=actual.intensity*0.7;
  const beta=0.01**(2*order-3)/1e9**exponent;
  const effective=-Math.expm1(-exponent*300*0.0001)/(exponent*300);
  const expected=Math.exp(-300*0.0001)*(1+exponent*beta*effective*localIntensity**exponent)**(-1/exponent);
  assert.ok(Math.abs(expected-actual.linearTransmission*M.survival(0.3,0,order,actual.loss))<1e-10);
}
console.log('PASS: SI conversions, phase, power/waist scaling and combined linear/multiphoton propagation.');
for(const aperture of ['open','closed']) for(const sign of [-1,0,1]) {
  const settings={aperture,sign,phase:0.3,opticalDepth:0.7,saturation:true,saturationRatio:4};
  const center=M.response(0,settings), far=M.response(10000,settings);
  assert.ok(center.flux>0 && center.flux<=1);
  assert.ok(Math.abs(far.transmission-1)<0.0001);
  if(aperture==='open') {
    assert.ok(center.transmission>1);
    assert.ok(Math.abs(center.transmission-M.response(0,{...settings,sign:-sign}).transmission)<1e-12);
    assert.ok(center.transmission>M.response(1,settings).transmission);
  }
  for(const order of [2,3,4]) {
    const absorbing=M.response(0,{aperture,sign,phase:0.3,order,loss:0.8});
    assert.ok(absorbing.flux<center.openFlux);
    if(aperture==='open')assert.ok(absorbing.transmission<1);
  }
  const linear=M.response(0,{aperture,sign:0,opticalDepth:0.7});
  assert.ok(Math.abs(linear.flux/Math.exp(-0.7)-(aperture==='open'?1:M.S))<1e-12);
  assert.ok(Math.abs(linear.transmission-1)<1e-12);
}
for(const relativeIntensity of [0,0.1,1,5]) {
  const transmission=M.saturableTransmission(relativeIntensity,0.7);
  assert.ok(transmission>=Math.exp(-0.7)&&transmission<=1);
  assert.ok(Math.abs(Math.log(transmission)+relativeIntensity*(transmission-1)+0.7)<1e-12);
}
for(const settings of [
  {aperture:'open',saturation:true,saturationRatio:5,opticalDepth:0.7},
  {aperture:'closed',sign:-1,phase:0.3,saturation:true,saturationRatio:5,opticalDepth:0.7},
  {aperture:'open',opticalDepth:0.7}
]) {
  const r=M.response(0,settings);
  const fraction=packets.filter(p=>p.absorptionDraw<M.radialTransmission(p.u,0,settings)
    &&(settings.aperture==='open'||p.collectionDraw<r.acceptance)).length/N;
  assert.ok(Math.abs(fraction-r.flux)<0.002);
}
console.log('PASS: independent detection/sign/absorption, saturable peak, linear normalization and packet power conservation.');

// Physical aperture diameter: preserve the original reference and vary collection only.
assert.ok(Math.abs(M.response(0,{radius:M.collectionRadius(1)}).baseline-0.25)<1e-12);
for (const settings of [
  {sign:1,phase:0.5},
  {sign:-1,phase:0.5,order:3,loss:0.6},
  {sign:0,saturation:true,saturationRatio:5,opticalDepth:0.7}
]) for (const x of [-1,0,1]) {
  let previousFlux = 0;
  for (const diameter of [0.1,0.5,1,2,4]) {
    const radius = M.collectionRadius(diameter);
    const response = M.response(x,{...settings,radius,aperture:'closed'});
    const open = M.response(x,{...settings,radius,aperture:'open'});
    const expectedBaseline = 1-Math.exp(-2*(diameter/2/M.referenceBeamRadiusMM)**2);
    assert.ok(Math.abs(response.baseline-expectedBaseline)<1e-12);
    assert.ok(response.flux>=previousFlux-1e-12 && response.flux<=open.flux+1e-12);
    assert.ok(Math.abs(open.flux-M.response(x,{...settings,aperture:'open'}).flux)<1e-12);
    const measured=packets.filter(p=>p.absorptionDraw<M.radialTransmission(p.u,x,settings) && p.collectionDraw<response.acceptance).length/N;
    assert.ok(Math.abs(measured-response.flux)<0.002);
    previousFlux=response.flux;
  }
}
const narrow=M.response(0.858,{sign:1,phase:0.5,radius:M.collectionRadius(0.1)});
const wide=M.response(0.858,{sign:1,phase:0.5,radius:M.collectionRadius(4)});
assert.ok(Math.abs(wide.transmission-1)<Math.abs(narrow.transmission-1));
console.log('PASS: variable physical aperture, reference normalization, packet acceptance and open-aperture invariance.');

// NLO report reference: finite circular aperture S=.50 and Gaussian temporal pulse.
const halfRadius=M.width(1)*Math.sqrt(Math.log(2)/2);
const reference=Array.from({length:401},(_,i)=>M.response(-4+i/50,{phase:.25,pulsed:true,radius:halfRadius}).transmission);
assert.ok(Math.abs(Math.min(...reference)-.9700)<.0002);
assert.ok(Math.abs(Math.max(...reference)-1.0283)<.0002);
const tinyRadius=M.width(1)*Math.sqrt(-Math.log1p(-1e-5)/2);
for(const x of [-20,-4,-1,0,1,4,20]) {
  const result=M.response(x,{phase:1e-4,pulsed:true,radius:tinyRadius}).transmission;
  const expected=1+4e-4*x/(Math.SQRT2*(1+x*x)*(9+x*x));
  assert.ok(Math.abs(result-expected)<2e-8);
}
for(const x of [-2,0,2])for(const settings of [{phase:.25,order:2,loss:.4},{phase:.25,order:4,loss:.8},{phase:.25,saturation:true,opticalDepth:.7,saturationRatio:5}]) {
  const open=M.response(x,{...settings,pulsed:true,aperture:'open'});
  const broad=M.response(x,{...settings,pulsed:true,radius:M.width(1)*4});
  assert.ok(Math.abs(broad.transmission-open.transmission)<.002);
}
console.log('PASS: NLO report finite-aperture benchmark, infinitesimal-aperture limit and near-open energy conservation.');

for (const settings of [
  {sign:1,phase:.25,order:2,loss:.568,pulsed:true},
  {sign:0,phase:0,order:4,loss:.7,pulsed:true},
  {sign:-1,phase:.25,saturation:true,opticalDepth:.7,saturationRatio:3,pulsed:true},
  {sign:0,phase:0,opticalDepth:.5,pulsed:true}
]) for (const x of [-2,0,2]) {
  const ca=M.response(x,{...settings,aperture:'closed'});
  const oa=M.response(x,{...settings,aperture:'open'});
  const plotted=M.displayedTransmission(ca,'closed');
  assert.ok(Math.abs(plotted-ca.transmission/oa.transmission)<1e-12);
  assert.equal(M.displayedTransmission(ca,'closed','ca'),ca.transmission);
  assert.equal(M.displayedTransmission(ca,'closed','ratio'),plotted);
  assert.equal(M.displayedTransmission(oa,'open'),oa.transmission);
  if(settings.opticalDepth===.5 && !settings.saturation) assert.ok(Math.abs(plotted-1)<1e-10);
}
console.log('PASS: displayed CA/OA equals independently normalized CA divided by OA; OA and linear-loss limits remain correct.');
