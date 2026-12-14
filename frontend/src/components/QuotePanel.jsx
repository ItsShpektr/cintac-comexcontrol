import { useEffect, useMemo, useState } from 'react'
import { Calculator, Container, FileDown, Route, Ship } from 'lucide-react'
import { apiFetch } from '../lib/api'

function money(value, currency = 'USD') {
  return new Intl.NumberFormat('es-CL', {
    style: 'currency',
    currency,
    maximumFractionDigits: currency === 'CLP' ? 0 : 2,
  }).format(Number(value || 0))
}

function formatPortCountry(port, country) {
  return country ? `${port} (${country})` : (port || '')
}

export default function QuotePanel() {
  const [catalog, setCatalog] = useState({ version_id: null, origenes: [], destinos: [], rutas: [] })
  const [form, setForm] = useState({
    tipo_operacion: 'Importación',
    puerto_origen: '',
    puerto_destino: '',
    tipo_contenedor: 'auto',
    peso: '',
    unidad_peso: 'ton',
    volumen_m3: '',
    piezas_largas: false,
    contingencia_dias: 0,
    tipo_cambio_clp_usd: '',
    flete_local_usd: '',
    gastos_puerto_usd: '',
    valor_carga_usd: '',
  })
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    apiFetch('/api/routes')
      .then((data) => {
        setCatalog({
          version_id: data?.version_id ?? null,
          origenes: Array.isArray(data?.origenes) ? data.origenes : [],
          destinos: Array.isArray(data?.destinos) ? data.destinos : [],
          rutas: Array.isArray(data?.rutas) ? data.rutas : [],
        })
      })
      .catch((err) => setError(err?.message || 'No se pudieron cargar las rutas activas'))
  }, [])

  const routesForOperation = useMemo(() => {
    const rutas = Array.isArray(catalog?.rutas) ? catalog.rutas : []
    return rutas.filter(
      (route) => (route.tipo_operacion || 'Importación') === form.tipo_operacion,
    )
  }, [catalog, form.tipo_operacion])

  const originsForOperation = useMemo(
    () => [...new Set(routesForOperation.map((route) => route.origen))].sort(),
    [routesForOperation],
  )

  const destinationsForOrigin = useMemo(() => {
    if (!form.puerto_origen) return []
    return [...new Set(
      routesForOperation
        .filter((route) => route.origen === form.puerto_origen)
        .map((route) => route.destino),
    )].sort()
  }, [routesForOperation, form.puerto_origen])

  const weightInTons = useMemo(() => {
    const value = Number(form.peso)
    if (!Number.isFinite(value) || value <= 0) return 0
    return form.unidad_peso === 'kg' ? value / 1000 : value
  }, [form.peso, form.unidad_peso])

  const volumeInM3 = useMemo(() => {
    const value = Number(form.volumen_m3)
    if (!Number.isFinite(value) || value <= 0) return 0
    return value
  }, [form.volumen_m3])

  const cant20 = useMemo(() => {
    if (weightInTons <= 0) return 0
    return Math.max(
      1,
      Math.ceil(weightInTons / 23),
      volumeInM3 > 0 ? Math.ceil(volumeInM3 / 28) : 0,
    )
  }, [weightInTons, volumeInM3])

  const cant40 = useMemo(() => {
    if (weightInTons <= 0) return 0
    return Math.max(
      1,
      Math.ceil(weightInTons / 25),
      volumeInM3 > 0 ? Math.ceil(volumeInM3 / 58) : 0,
    )
  }, [weightInTons, volumeInM3])

  const maxToneladasBarco = form.tipo_contenedor === "40'" ? 300000 : 552000
  const conflictoLargoManual20 = form.tipo_contenedor === "20'" && form.piezas_largas

  const excedeBarco = useMemo(() => {
    if (weightInTons <= 0) return false
    if (form.tipo_contenedor === "20'") return cant20 > 24000
    if (form.tipo_contenedor === "40'") return cant40 > 12000
    if (form.piezas_largas) return cant40 > 12000
    return cant20 > 24000 && cant40 > 12000
  }, [weightInTons, form.tipo_contenedor, form.piezas_largas, cant20, cant40])

  const update = (key, value) => {
    setForm((current) => {
      const next = { ...current, [key]: value }
      if (key === 'tipo_operacion') {
        next.puerto_origen = ''
        next.puerto_destino = ''
      }
      if (key === 'puerto_origen') next.puerto_destino = ''
      return next
    })
  }

  const submit = async (event) => {
    event.preventDefault()
    if (conflictoLargoManual20) {
      setError("Las piezas de más de 5,8 m requieren contenedor de 40' o selección automática.")
      return
    }
    if (excedeBarco) {
      setError('La carga supera el máximo permitido por barco (24.000 cont. de 20’ o 12.000 cont. de 40’).')
      return
    }
    setLoading(true)
    setError('')
    setResult(null)

    try {
      const payload = {
        tipo_operacion: form.tipo_operacion,
        puerto_origen: form.puerto_origen,
        puerto_destino: form.puerto_destino,
        tipo_contenedor: form.tipo_contenedor,
        peso_toneladas: weightInTons,
        volumen_m3: form.volumen_m3 === '' ? null : Number(form.volumen_m3),
        piezas_largas: Boolean(form.piezas_largas),
        contingencia_dias: Number(form.contingencia_dias || 0),
        tipo_cambio_clp_usd: form.tipo_cambio_clp_usd ? Number(form.tipo_cambio_clp_usd) : null,
        flete_local_usd: form.flete_local_usd === '' ? null : Number(form.flete_local_usd),
        gastos_puerto_usd: form.gastos_puerto_usd === '' ? null : Number(form.gastos_puerto_usd),
        valor_carga_usd: form.valor_carga_usd === '' ? null : Number(form.valor_carga_usd),
      }

      setResult(await apiFetch('/api/cotizar', {
        method: 'POST',
        body: JSON.stringify(payload),
      }))
    } catch (err) {
      setError(err?.message || 'Error al calcular la cotización')
    } finally {
      setLoading(false)
    }
  }

  const downloadReport = () => {
    if (!result) return

    const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({
      '&': '&',
      '<': '<',
      '>': '>',
      '"': '"',
      "'": '\x26#39;',
    })[character])

    const fecha = new Date().toLocaleString('es-CL')
    const referencia = result.referencia || `#${result.cotizacion_id}`
    const origenConPais = formatPortCountry(result.puerto_origen, result.pais_origen)
    const destinoConPais = formatPortCountry(result.puerto_destino, result.pais_destino)
    const peso = Number(result.peso_toneladas ?? weightInTons)
    const pesoKg = peso * 1000
    const capacidadPorContenedor = result.tipo_contenedor === "20'" ? 23 : 25
    const capacidadTotal = result.cantidad_contenedores * capacidadPorContenedor
    const ocupacionPct = capacidadTotal > 0 ? (peso / capacidadTotal) * 100 : 0
    const formatNumber = (value, maximumFractionDigits = 3) => Number(value).toLocaleString('es-CL', {
      maximumFractionDigits,
    })
    const formatRange = (min, max, currency = 'USD') => min === max
      ? money(min, currency)
      : `${money(min, currency)} – ${money(max, currency)}`
    const formatDays = (min, max) => min === max ? `${min} días` : `${min}–${max} días`

    const alternativas = Array.isArray(result.alternativas) ? result.alternativas : []
    const filasAlternativas = alternativas
      .map((item) => {
        const baseMin = item.transito_base_min_dias ?? Math.max(0, item.transito_min_dias - result.contingencia_dias)
        const baseMax = item.transito_base_max_dias ?? Math.max(0, item.transito_max_dias - result.contingencia_dias)
        const unitMin = item.tarifa_min_usd ?? item.flete_min_usd / result.cantidad_contenedores
        const unitMax = item.tarifa_max_usd ?? item.flete_max_usd / result.cantidad_contenedores
        const tonMin = peso > 0 ? item.flete_min_usd / peso : 0
        const tonMax = peso > 0 ? item.flete_max_usd / peso : 0

        return `
        <tr>
          <td><strong>${escapeHtml(item.tipo_ruta)}</strong></td>
          <td>${formatRange(unitMin, unitMax)}<div class="sub">por contenedor</div></td>
          <td>${formatRange(item.flete_min_usd, item.flete_max_usd)}</td>
          <td><strong>${formatRange(item.total_min_usd, item.total_max_usd)}</strong></td>
          <td>${item.total_min_clp != null && item.total_max_clp != null
            ? formatRange(item.total_min_clp, item.total_max_clp, 'CLP')
            : 'No aplicado'}</td>
          <td>${formatRange(tonMin, tonMax)}/ton</td>
          <td><strong>${formatDays(item.transito_min_dias, item.transito_max_dias)}</strong>
            ${result.contingencia_dias > 0 ? `<div class="sub">${formatDays(baseMin, baseMax)} base + ${escapeHtml(result.contingencia_dias)} día(s) contingencia</div>` : ''}
          </td>
        </tr>`
      })
      .join('')

    const tipoCambio = result.tipo_cambio_clp_usd
    const fleteLocal = Number(result.flete_local_usd || 0)
    const gastosPuerto = Number(result.gastos_puerto_usd || 0)
    const valorCarga = Number(result.valor_carga_usd || 0)
    const win = window.open('', '_blank', 'width=1100,height=850')
    if (!win) {
      setError('Permite las ventanas emergentes en tu navegador para descargar el informe.')
      return
    }

    win.document.write(`
      <!DOCTYPE html>
      <html lang="es">
      <head>
        <meta charset="UTF-8" />
        <title>Informe Cotización ${escapeHtml(referencia)}</title>
        <style>
          body { font-family: Arial, sans-serif; color: #0f172a; padding: 32px; max-width: 1100px; margin: auto; }
          .header { display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 20px; }
          .header h1 { margin: 0; font-size: 20px; }
          .header p { margin: 4px 0 0; font-size: 13px; color: #475569; }
          .meta { text-align: right; font-size: 12px; color: #475569; line-height: 1.5; }
          .section-title { font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: #475569; margin: 18px 0 8px; font-weight: bold; }
          .summary { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 20px; background: #f8fafc; border: 1px solid #e2e8f0; padding: 14px 16px; border-radius: 6px; margin-bottom: 20px; font-size: 13px; }
          .formula-box { background: #f1f5f9; border-left: 4px solid #334155; padding: 10px 14px; font-size: 12.5px; margin-bottom: 18px; line-height: 1.6; }
          table { width: 100%; border-collapse: collapse; margin-bottom: 20px; font-size: 12px; }
          th, td { border: 1px solid #cbd5e1; padding: 8px; text-align: left; vertical-align: top; }
          th { background: #f1f5f9; color: #334155; }
          .sub { font-size: 10.5px; color: #64748b; margin-top: 3px; }
          .note { font-size: 12px; color: #475569; background: #f8fafc; padding: 12px; border-left: 4px solid #0f172a; }
          @media print { body { padding: 0; } }
        </style>
      </head>
      <body>
        <div class="header">
          <div><h1>CINTAC ComexControl</h1><p>Informe Técnico y Referencial de Cotización Marítima (${escapeHtml(result.tipo_operacion)})</p></div>
          <div class="meta"><div><strong>${escapeHtml(referencia)}</strong></div><div>Versión tarifario: #${escapeHtml(result.version_id ?? '—')}</div><div>Emitido: ${escapeHtml(fecha)}</div></div>
        </div>
        <div class="section-title">1. Parámetros de la operación</div>
        <div class="summary">
          <div><strong>Operación:</strong> ${escapeHtml(result.tipo_operacion)}</div>
          <div><strong>Ruta:</strong> ${escapeHtml(origenConPais)} → ${escapeHtml(destinoConPais)}</div>
          <div><strong>Origen:</strong> ${escapeHtml(origenConPais)}</div>
          <div><strong>Destino:</strong> ${escapeHtml(destinoConPais)}</div>
          <div><strong>Equipamiento:</strong> ${escapeHtml(result.cantidad_contenedores)} × contenedor ${escapeHtml(result.tipo_contenedor)} (máx. ${capacidadPorContenedor} ton c/u)</div>
          <div><strong>Peso de carga:</strong> ${formatNumber(peso)} ton (${formatNumber(pesoKg, 0)} kg)</div>
          <div><strong>Volumen informado:</strong> ${result.volumen_m3 ? `${formatNumber(result.volumen_m3)} m³` : 'No informado'}</div>
          <div><strong>Piezas > 5,8 m:</strong> ${result.piezas_largas ? 'Sí (requiere 40’)' : 'No'}</div>
          <div><strong>Contingencia:</strong> ${escapeHtml(result.contingencia_dias)} día(s)</div>
          <div><strong>Flete local (opcional):</strong> ${fleteLocal > 0 ? money(fleteLocal) : 'No informado'}</div>
          <div><strong>Gastos en puerto (opcional):</strong> ${gastosPuerto > 0 ? money(gastosPuerto) : 'No informado'}</div>
          <div><strong>Valor declarado de mercancía:</strong> ${valorCarga > 0 ? money(valorCarga) : 'No informado'}</div>
          <div><strong>Tipo de cambio aplicado:</strong> ${tipoCambio ? `${money(tipoCambio, 'CLP')} / USD` : 'No aplicado'}</div>
        </div>
        <div class="section-title">2. Trazabilidad del cubicaje y fórmulas</div>
        <div class="formula-box">
          ${result.motivo_contenedor ? `<div><strong>Selección automática:</strong> ${escapeHtml(result.motivo_contenedor)}</div>` : ''}
          <div><strong>Contenedores requeridos:</strong> ${escapeHtml(result.cantidad_contenedores)} contenedor(es) de ${escapeHtml(result.tipo_contenedor)} (por peso: techo(${formatNumber(peso)} ton ÷ ${capacidadPorContenedor} ton/cont.)).</div>
          <div><strong>Capacidad total de peso:</strong> ${formatNumber(capacidadTotal)} ton. <strong>Ocupación por peso:</strong> ${formatNumber(ocupacionPct, 1)}% (${formatNumber(peso)} ÷ ${formatNumber(capacidadTotal)} ton).</div>
          <div><strong>Total referencial USD:</strong> flete marítimo + flete local (${money(fleteLocal)}) + gastos en puerto (${money(gastosPuerto)}) + valor mercancía (${money(valorCarga)}).</div>
          ${tipoCambio ? `<div><strong>Conversión CLP:</strong> total referencial USD × ${money(tipoCambio, 'CLP')} por USD.</div>` : ''}
        </div>
        <table>
          <thead><tr><th>Alternativa</th><th>Tarifa unitaria USD/cont.</th><th>Flete marítimo USD</th><th>Total referencial USD*</th><th>Total referencial CLP*</th><th>Flete USD/ton</th><th>Tránsito estimado</th></tr></thead>
          <tbody>${filasAlternativas}</tbody>
        </table>
        <div class="note"><strong>Nota:</strong> Valores correspondientes a <strong>flete internacional sin IVA</strong>. *El total referencial incorpora únicamente los costos locales, gastos portuarios y valor de mercancía declarados opcionalmente por el analista.</div>
        <script>window.onload = function () { window.print(); };</script>
      </body>
      </html>
    `)
    win.document.close()
  }

  return (
    <div className="stack-lg">
      <section className="hero-card">
        <div>
          <p className="eyebrow">Cotizador marítimo</p>
          <h2>Evaluación de flete internacional</h2>
          <p className="muted">La cotización usa exclusivamente la versión activa y validada de tarifas.</p>
        </div>
        <Ship size={44} strokeWidth={1.5} />
      </section>

      <section className="panel">
        <div className="panel-heading">
          <div>
            <h3>Nueva cotización</h3>
            <p className="muted">
              Capacidad por contenedor: 23 ton / 28 m³ (20’) y 25 ton / 58 m³ (40’). Tope máximo por buque: 24.000 cont. de 20’ o 12.000 cont. de 40’.
            </p>
          </div>
          <span className="status-pill">Versión #{catalog?.version_id || '—'}</span>
        </div>

        <div style={{ display: 'flex', gap: '10px', marginBottom: '18px' }}>
          {['Importación', 'Exportación'].map((operation) => (
            <button
              key={operation}
              type="button"
              className={form.tipo_operacion === operation ? 'button button-primary' : 'button'}
              onClick={() => update('tipo_operacion', operation)}
            >
              {operation}
            </button>
          ))}
        </div>

        {error && <div className="alert alert-error">{error}</div>}
        {catalog?.version_id && originsForOperation.length === 0 && (
          <div className="alert alert-error">
            No hay rutas de {form.tipo_operacion} cargadas en el tarifario activo.
          </div>
        )}

        <form className="quote-grid" onSubmit={submit}>
          <label className="field">
            <span>Puerto de origen ({form.tipo_operacion})</span>
            <select value={form.puerto_origen} onChange={(e) => update('puerto_origen', e.target.value)} required>
              <option value="">Seleccione un origen</option>
              {originsForOperation.map((origin) => <option key={origin}>{origin}</option>)}
            </select>
          </label>

          <label className="field">
            <span>Puerto de destino</span>
            <select
              value={form.puerto_destino}
              onChange={(e) => update('puerto_destino', e.target.value)}
              required
              disabled={!form.puerto_origen}
            >
              <option value="">Seleccione un destino</option>
              {destinationsForOrigin.map((destination) => <option key={destination}>{destination}</option>)}
            </select>
          </label>

          <label className="field">
            <span>Tipo de contenedor</span>
            <select value={form.tipo_contenedor} onChange={(e) => update('tipo_contenedor', e.target.value)}>
              <option value="auto">Automático (Menor costo / cubicaje)</option>
              <option value="20'">20 pies — Manual (máx. 23 ton / 28 m³)</option>
              <option value="40'">40 pies — Manual (máx. 25 ton / 58 m³)</option>
            </select>
            {conflictoLargoManual20 && (
              <small style={{ color: '#b91c1c', fontWeight: 600 }}>
                Piezas {'>'} 5,8 m requieren 40’ o modo Automático.
              </small>
            )}
          </label>

          <label className="field">
            <span>Peso total de carga</span>
            <div className="inline-inputs">
              <input
                type="number"
                min="0.01"
                max={form.unidad_peso === 'kg' ? String(maxToneladasBarco * 1000) : String(maxToneladasBarco)}
                step="0.01"
                value={form.peso}
                onChange={(e) => update('peso', e.target.value)}
                required
                placeholder={form.unidad_peso === 'kg' ? 'Ej. 48500' : 'Ej. 48.5'}
              />
              <select value={form.unidad_peso} onChange={(e) => update('unidad_peso', e.target.value)}>
                <option value="ton">ton</option>
                <option value="kg">kg</option>
              </select>
            </div>
            <small style={excedeBarco ? { color: '#b91c1c', fontWeight: 600 } : undefined}>
              {weightInTons > 0
                ? form.tipo_contenedor === 'auto'
                  ? form.piezas_largas
                    ? `${weightInTons.toLocaleString('es-CL', { maximumFractionDigits: 3 })} ton · ${cant40.toLocaleString('es-CL')} × 40' (piezas > 5,8 m)${excedeBarco ? ' (Supera tope de 12.000)' : ''}`
                    : `${weightInTons.toLocaleString('es-CL', { maximumFractionDigits: 3 })} ton · Evalúa ${cant20.toLocaleString('es-CL')} × 20' vs. ${cant40.toLocaleString('es-CL')} × 40'${excedeBarco ? ' (Supera tope del buque)' : ''}`
                  : form.tipo_contenedor === "20'"
                    ? `${weightInTons.toLocaleString('es-CL', { maximumFractionDigits: 3 })} ton · ${cant20.toLocaleString('es-CL')} contenedor(es)${excedeBarco ? ' (Supera tope de 24.000)' : ''}`
                    : `${weightInTons.toLocaleString('es-CL', { maximumFractionDigits: 3 })} ton · ${cant40.toLocaleString('es-CL')} contenedor(es)${excedeBarco ? ' (Supera tope de 12.000)' : ''}`
                : 'Automático elige el formato más económico según peso, volumen y tarifa'}
            </small>
          </label>

          <div className="field">
            <span>Volumen total (m³, opcional)</span>
            <input
              type="number"
              min="0.01"
              max="700000"
              step="0.01"
              value={form.volumen_m3}
              onChange={(e) => update('volumen_m3', e.target.value)}
              placeholder="Opcional (ej. 35)"
            />
            <label style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '6px', fontSize: '0.85rem', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={form.piezas_largas}
                onChange={(e) => update('piezas_largas', e.target.checked)}
              />
              <span>Piezas de más de 5,8 m de largo (forzar 40’)</span>
            </label>
          </div>

          <label className="field">
            <span>Flete local (USD, opcional)</span>
            <input
              type="number"
              min="0"
              max="100000000"
              step="0.01"
              value={form.flete_local_usd}
              onChange={(e) => update('flete_local_usd', e.target.value)}
              placeholder="Opcional"
            />
          </label>

          <label className="field">
            <span>Gastos en el puerto (USD, opcional)</span>
            <input
              type="number"
              min="0"
              max="100000000"
              step="0.01"
              value={form.gastos_puerto_usd}
              onChange={(e) => update('gastos_puerto_usd', e.target.value)}
              placeholder="Opcional"
            />
          </label>

          <label className="field">
            <span>Valor de la mercancía (USD, opcional)</span>
            <input
              type="number"
              min="0"
              max="100000000"
              step="0.01"
              value={form.valor_carga_usd}
              onChange={(e) => update('valor_carga_usd', e.target.value)}
              placeholder="Opcional (si solo cotiza flete, dejar vacío)"
            />
          </label>

          <label className="field">
            <span>Contingencia (días)</span>
            <input
              type="number"
              min="0"
              max="30"
              value={form.contingencia_dias}
              onChange={(e) => update('contingencia_dias', e.target.value)}
            />
          </label>

          <label className="field">
            <span>Tipo de cambio CLP por USD (opcional)</span>
            <input
              type="number"
              min="1"
              step="0.01"
              value={form.tipo_cambio_clp_usd}
              onChange={(e) => update('tipo_cambio_clp_usd', e.target.value)}
              placeholder="Valor validado por COMEX"
            />
            <small>El sistema no inventa ni descarga automáticamente un tipo de cambio.</small>
          </label>

          <button
            className="button button-primary quote-submit"
            type="submit"
            disabled={loading || !catalog?.version_id || excedeBarco || conflictoLargoManual20}
          >
            <Calculator size={18} /> {loading ? 'Calculando…' : `Calcular ${form.tipo_operacion.toLowerCase()}`}
          </button>
        </form>
      </section>

      {result && (
        <section className="panel">
          <div className="result-summary" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
            <div style={{ display: 'flex', gap: '16px', flexWrap: 'wrap', alignItems: 'center' }}>
              <span className="status-pill">{result.referencia} · {result.tipo_operacion}</span>
              <div>
                <Route size={20} />
                <span>
                  {formatPortCountry(result.puerto_origen, result.pais_origen)} → {formatPortCountry(result.puerto_destino, result.pais_destino)}
                </span>
              </div>
              <div><Container size={20} /><span>{result.cantidad_contenedores} contenedor(es) de {result.tipo_contenedor}</span></div>
            </div>
            <button type="button" className="button" onClick={downloadReport}>
              <FileDown size={18} /> Descargar informe
            </button>
          </div>

          {result.motivo_contenedor && (
            <div
              className="alert"
              style={{
                background: '#eff6ff',
                border: '1px solid #bfdbfe',
                color: '#1e3a8a',
                marginBottom: '16px',
              }}
            >
              {result.motivo_contenedor}
            </div>
          )}

          <div className="alternatives-grid">
            {(Array.isArray(result.alternativas) ? result.alternativas : []).map((item) => (
              <article className="alternative-card" key={item.tarifa_id}>
                <div className="alternative-top">
                  <span className="route-type">{item.tipo_ruta}</span>
                </div>
                <div className="result-meta">
                  <span>Flete marítimo ({result.cantidad_contenedores} × {result.tipo_contenedor}): {money(item.flete_min_usd)} – {money(item.flete_max_usd)}</span>
                  {result.flete_local_usd > 0 && (
                    <span>Flete local: {money(result.flete_local_usd)}</span>
                  )}
                  {result.gastos_puerto_usd > 0 && (
                    <span>Gastos en puerto: {money(result.gastos_puerto_usd)}</span>
                  )}
                  {result.valor_carga_usd > 0 && (
                    <span>Valor declarado de mercancía: {money(result.valor_carga_usd)}</span>
                  )}
                </div>
                <div className="price-range">Total referencial: {money(item.total_min_usd)} – {money(item.total_max_usd)}</div>
                {item.total_min_clp != null && item.total_max_clp != null && (
                  <div className="clp-range">
                    Aprox. {money(item.total_min_clp, 'CLP')} – {money(item.total_max_clp, 'CLP')}
                  </div>
                )}
                <div className="result-meta">
                  <span>Tránsito: {item.transito_min_dias}–{item.transito_max_dias} días</span>
                  {result.contingencia_dias > 0 && <span>Incluye {result.contingencia_dias} día(s) de contingencia</span>}
                </div>
              </article>
            ))}
          </div>

          <p className="footnote">
            Referencia {result.referencia} ({result.tipo_operacion}). Valores correspondientes a flete internacional sin IVA.
          </p>
        </section>
      )}
    </div>
  )
}