"""Ajustes Z-scan de muestra delgada; unidades internas SI salvo z en mm."""
from pathlib import Path
import json
import numpy as np
from scipy.optimize import curve_fit
from numpy.polynomial.hermite import hermgauss

_NODES, _WEIGHTS = hermgauss(64)


def oa_model(z, amplitude, q0, focus_mm, zr_mm, regime):
    q = q0 / (1 + ((np.asarray(z) - focus_mm) / zr_mm) ** 2)
    if regime == 'cw':
        return amplitude * np.where(np.abs(q) < 1e-10, 1.0, np.log1p(q) / np.where(q == 0, 1, q))
    if regime == 'pulso_gaussiano':
        v = q[..., None] * np.exp(-_NODES**2)
        ratio = np.ones_like(v)
        np.divide(np.log1p(v), v, out=ratio, where=np.abs(v) > 1e-12)
        return amplitude * np.sum(_WEIGHTS * ratio, axis=-1) / np.sqrt(np.pi)
    raise ValueError("REGIMEN debe ser 'cw' o 'pulso_gaussiano'.")


def ratio_model(z, amplitude, phase_mean, focus_mm, zr_mm):
    x = (np.asarray(z) - focus_mm) / zr_mm
    return amplitude * (1 + 4 * phase_mean * x / ((1 + x*x) * (9 + x*x)))


def effective_length(length_m, alpha_m):
    if length_m is None or alpha_m is None:
        return None
    if not np.isfinite(length_m) or length_m <= 0 or not np.isfinite(alpha_m) or alpha_m < 0:
        raise ValueError('ESPESOR_M debe ser positivo y ALPHA_M_INV no negativo.')
    return length_m if alpha_m == 0 else -np.expm1(-alpha_m * length_m) / alpha_m


def fit_one(rows, roi, regime, zr_mm, wavelength_m=None, intensity_w_m2=None,
            length_m=None, alpha_m=None, small_aperture_confirmed=False):
    if regime not in ('cw', 'pulso_gaussiano'):
        raise ValueError("Indique REGIMEN = 'cw' o 'pulso_gaussiano'.")
    if zr_mm is None or not np.isfinite(zr_mm) or zr_mm <= 0:
        raise ValueError('Indique ZR_MM medido o calculado, mayor que cero.')
    for name, value in [('LAMBDA_M', wavelength_m), ('I0_W_M2', intensity_w_m2)]:
        if value is not None and (not np.isfinite(value) or value <= 0):
            raise ValueError(f'{name} debe ser positivo o None.')
    leff = effective_length(length_m, alpha_m)
    valid = [r for r in rows if np.isfinite(r['z_actual_mm']) and np.isfinite(r['oa_over_oa_ref'])]
    if len(valid) < 5 or len({r['z_actual_mm'] for r in valid}) < 5:
        raise ValueError('Se requieren al menos cinco posiciones Z distintas con OA finita.')
    z = np.array([r['z_actual_mm'] for r in valid], float)
    oa = np.array([r['oa_over_oa_ref'] for r in valid], float)
    if np.any(oa <= 0):
        raise ValueError('La señal OA debe ser positiva en todas las posiciones utilizadas.')
    low, high = float(z.min()), float(z.max())
    baseline = float(np.median(oa))
    candidates = []
    for qstart, focus in [(0.1, z[np.argmin(oa)]), (-0.1, z[np.argmax(oa)]),
                          (0.1, (low+high)/2), (-0.1, (low+high)/2)]:
        try:
            params, cov = curve_fit(lambda zz, a, q, z0: oa_model(zz, a, q, z0, zr_mm, regime),
                                    z, oa, p0=[baseline, qstart, focus],
                                    bounds=([1e-12, -0.95, low], [np.inf, 20, high]), maxfev=30000)
            candidates.append((np.sum((oa-oa_model(z, *params, zr_mm, regime))**2), params, cov))
        except RuntimeError:
            continue
    if not candidates:
        raise ValueError('El ajuste OA no convergió; revise ZR y los datos.')
    _, p, covariance = min(candidates, key=lambda item: item[0])
    warnings = ['Ajuste sin ponderación; las incertidumbres no incluyen calibración ni error sistemático.',
                'Las líneas de base libres no cambian la normalización OA de referencia de los datos originales.']
    if any(not r['point_complete'] for r in valid): warnings.append('Se incluyeron posiciones parciales.')
    if any(r['saturated_pixels'] > 0 for r in valid): warnings.append('Hay imágenes saturadas: los resultados pueden estar sesgados.')
    if p[1] < 0: warnings.append('β negativo describe una respuesta efectiva local; no identifica por sí solo absorción saturable.')
    if not np.isfinite(covariance[1, 1]) or abs(p[1]) <= 2*np.sqrt(covariance[1, 1]):
        warnings.append('q0 no se distingue claramente de cero según el error estadístico del ajuste; no confirma absorción no lineal.')
    if abs(p[1]) > 1: warnings.append('Absorción intensa: CA/OA puede no separar bien la refracción de la absorción.')
    if high-low < 4*zr_mm: warnings.append('El intervalo cubre menos de 4 zR; línea de base y parámetros pueden estar mal determinados.')
    output = {'regimen': regime, 'zr_mm': float(zr_mm), 'n_points_oa': len(z),
              'oa_amplitud': float(p[0]), 'q0': float(p[1]), 'foco_oa_mm': float(p[2]),
              'q0_error_ajuste': float(np.sqrt(covariance[1,1])), 'leff_m': leff,
              'beta_m_w': float(p[1]/(intensity_w_m2*leff)) if intensity_w_m2 and leff else None,
              'n2_m2_w': None, 'advertencias': warnings}
    ratio_fit = None
    if getattr(roi, 'tracking', False):
        warnings.append('CA/OA no se ajusta: el ROI automático se mueve en cada imagen. Use manual fijo.')
    elif not hasattr(roi, 'radius'):
        warnings.append('CA/OA no se ajusta: se necesita un ROI circular fijo.')
    elif not small_aperture_confirmed:
        warnings.append('CA/OA no se ajusta: confirme apertura pequeña, centrada y campo lejano.')
    else:
        rv = [r for r in valid if np.isfinite(r['ca_over_oa'])]
        if len(rv) < 5 or len({r['z_actual_mm'] for r in rv}) < 5:
            warnings.append('CA/OA no se ajusta: faltan cinco posiciones válidas.')
        else:
            rz = np.array([r['z_actual_mm'] for r in rv], float)
            ry = np.array([r['ca_over_oa'] for r in rv], float)
            if np.any(ry <= 0):
                raise ValueError('CA/OA debe ser positivo para el ajuste de apertura cerrada.')
            candidates = []
            for focus in (float(p[2]), (low+high)/2, low+(high-low)*.25, low+(high-low)*.75):
                for phase in (-.1, .1):
                    try:
                        params, cov = curve_fit(lambda zz, a, phase, z0: ratio_model(zz, a, phase, z0, zr_mm),
                                                rz, ry, p0=[float(np.median(ry)), phase, focus],
                                                bounds=([1e-12, -1, low], [np.inf, 1, high]), maxfev=30000)
                        candidates.append((np.sum((ry-ratio_model(rz, *params, zr_mm))**2), params, cov))
                    except RuntimeError:
                        continue
            if not candidates:
                raise ValueError('El ajuste CA/OA no convergió; revise ZR y los datos.')
            _, rp, rcov = min(candidates, key=lambda item: item[0])
            output.update(ratio_amplitud=float(rp[0]), fase_media_rad=float(rp[1]),
                          fase_media_error_ajuste=float(np.sqrt(rcov[1,1])), foco_ca_mm=float(rp[2]))
            if not np.isfinite(rcov[1, 1]) or abs(rp[1]) <= 2*np.sqrt(rcov[1, 1]):
                warnings.append('La fase no se distingue claramente de cero según el error estadístico; no confirma refracción no lineal.')
            factor = np.sqrt(2) if regime == 'pulso_gaussiano' else 1.0
            if wavelength_m and intensity_w_m2 and leff:
                output['n2_m2_w'] = float(factor*rp[1]/((2*np.pi/wavelength_m)*intensity_w_m2*leff))
            if abs(rp[1]) > 0.5:
                warnings.append('Fase media grande: el modelo lineal de CA puede ser impreciso.')
            ratio_fit = rp
    return output, p, ratio_fit


def plot_fits(rows, output, oa_params, ratio_params, figsize=(11.5, 8.5)):
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=figsize, constrained_layout=True)
    z = np.array([r['z_actual_mm'] for r in rows], float)
    x = np.linspace(np.nanmin(z), np.nanmax(z), 500)
    for ax, key, ylabel in zip(axes, ('oa_over_oa_ref','ca_over_oa_ref','ca_over_oa'),
                               ('OA / OA_ref', 'CA / OA_ref', 'CA / OA')):
        ax.plot(z, [r[key] for r in rows], 'o', ms=4, label='Medida')
        ax.set_ylabel(ylabel, fontweight='bold'); ax.tick_params(direction='in', top=True, right=True)
        partial = [r for r in rows if not r['point_complete']]
        if partial: ax.plot([r['z_actual_mm'] for r in partial], [r[key] for r in partial], 'x', label='Parcial')
    axes[0].plot(x, oa_model(x, *oa_params, output['zr_mm'], output['regimen']), label='Ajuste OA')
    if ratio_params is not None:
        axes[2].plot(x, ratio_model(x, *ratio_params, output['zr_mm']), label='Ajuste CA/OA')
    axes[-1].set_xlabel('Posición Z (mm)', fontweight='bold')
    for ax in axes: ax.legend()
    return fig
