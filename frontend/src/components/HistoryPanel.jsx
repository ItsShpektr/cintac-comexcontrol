import { useEffect, useState } from 'react'
import { Clock3, Download, RotateCcw, Search } from 'lucide-react'
import { API_URL, apiFetch, getToken } from '../lib/api'

function toLocalDateISO(dateInput) {
  if (!dateInput) return ''
  const date = new Date(dateInput)
  if (Number.isNaN(date.getTime())) return ''
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function shiftDateISO(isoDate, days) {
  if (!isoDate) return ''
  const [y, m, d] = isoDate.split('-').map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d + days))
  return dt.toISOString().slice(0, 10)
}

const INITIAL_FILTERS = {
  referencia: '',
  tipo_operacion: '',
  modo_fecha: 'exacta', // 'exacta' | 'rango'
  fecha: '',
  fecha_desde: '',
  fecha_hasta: '',
}

export default function HistoryPanel() {
  const [rows, setRows] = useState([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [descargandoId, setDescargandoId] = useState(null)
  const [filters, setFilters] = useState(INITIAL_FILTERS)

  const cargarHistorial = async (activeFilters = filters) => {
    setLoading(true)
    setError('')
    try {
      const params = new URLSearchParams()
      if (activeFilters.referencia.trim()) {
        params.set('referencia', activeFilters.referencia.trim())
      }
      if (activeFilters.tipo_operacion) {
        params.set('tipo_operacion', activeFilters.tipo_operacion)
      }

      // Ampliamos +/- 1 día en la consulta al backend para cubrir diferencias UTC vs. hora local Chile
      if (activeFilters.modo_fecha === 'exacta' && activeFilters.fecha) {
        params.set('fecha_desde', shiftDateISO(activeFilters.fecha, -1))
        params.set('fecha_hasta', shiftDateISO(activeFilters.fecha, 1))
      } else if (activeFilters.modo_fecha === 'rango') {
        if (activeFilters.fecha_desde) {
          params.set('fecha_desde', shiftDateISO(activeFilters.fecha_desde, -1))
        }
        if (activeFilters.fecha_hasta) {
          params.set('fecha_hasta', shiftDateISO(activeFilters.fecha_hasta, 1))
        }
      }

      const query = params.toString()
      const data = await apiFetch(query ? `/api/history?${query}` : '/api/history')
      const list = Array.isArray(data) ? data : []

      // Filtrado exacto según la fecha local mostrada en la tabla (es-CL)
      const filtered = list.filter((row) => {
        const rowDate = toLocalDateISO(row.created_at)
        if (!rowDate) return true

        if (activeFilters.modo_fecha === 'exacta' && activeFilters.fecha) {
          return rowDate === activeFilters.fecha
        }
        if (activeFilters.modo_fecha === 'rango') {
          if (activeFilters.fecha_desde && rowDate < activeFilters.fecha_desde) return false
          if (activeFilters.fecha_hasta && rowDate > activeFilters.fecha_hasta) return false
        }
        return true
      })

      setRows(filtered)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    let active = true
    apiFetch('/api/history')
      .then((data) => {
        if (active) setRows(Array.isArray(data) ? data : [])
      })
      .catch((err) => {
        if (active) setError(err.message)
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [])

  const onSearch = (event) => {
    event.preventDefault()
    cargarHistorial(filters)
  }

  const onReset = () => {
    setFilters(INITIAL_FILTERS)
    cargarHistorial(INITIAL_FILTERS)
  }

  const toggleModoFecha = () => {
    setFilters((current) => ({
      ...current,
      modo_fecha: current.modo_fecha === 'exacta' ? 'rango' : 'exacta',
      fecha: '',
      fecha_desde: '',
      fecha_hasta: '',
    }))
  }

  async function descargarExcel(row) {
    setError('')
    setDescargandoId(row.id)

    try {
      const response = await fetch(`${API_URL}/api/history/${row.id}/excel`, {
        headers: { Authorization: `Bearer ${getToken()}` },
      })

      if (!response.ok) {
        throw new Error('No fue posible descargar la cotización')
      }

      const archivo = await response.blob()
      const url = URL.createObjectURL(archivo)
      const enlace = document.createElement('a')
      enlace.href = url
      enlace.download = `${row.referencia || `cotizacion_${row.id}`}.xlsx`
      document.body.appendChild(enlace)
      enlace.click()
      enlace.remove()

      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (err) {
      setError(err.message)
    } finally {
      setDescargandoId(null)
    }
  }

  return (
    <section className="panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Trazabilidad</p>
          <h3>Historial de cotizaciones</h3>
        </div>
        <Clock3 size={24} />
      </div>

      <form
        onSubmit={onSearch}
        style={{ display: 'flex', flexWrap: 'wrap', gap: '12px', alignItems: 'flex-end', marginBottom: '18px' }}
      >
        <label className="field" style={{ flex: '1 1 180px' }}>
          <span>N° Referencia</span>
          <input
            type="text"
            placeholder="Ej. COT-2026-0001 o 1"
            value={filters.referencia}
            onChange={(e) => setFilters((current) => ({ ...current, referencia: e.target.value }))}
          />
        </label>

        <label className="field" style={{ flex: '1 1 150px' }}>
          <span>Operación</span>
          <select
            value={filters.tipo_operacion}
            onChange={(e) => setFilters((current) => ({ ...current, tipo_operacion: e.target.value }))}
          >
            <option value="">Todas</option>
            <option value="Importación">Importación</option>
            <option value="Exportación">Exportación</option>
          </select>
        </label>

        {filters.modo_fecha === 'exacta' ? (
          <div className="field" style={{ flex: '1 1 180px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
              <span>Fecha de creación</span>
              <button
                type="button"
                onClick={toggleModoFecha}
                style={{
                  background: 'none',
                  border: 'none',
                  padding: 0,
                  color: '#2563eb',
                  fontSize: '0.78rem',
                  cursor: 'pointer',
                  textDecoration: 'underline',
                }}
              >
                Por rango
              </button>
            </div>
            <input
              type="date"
              value={filters.fecha}
              onChange={(e) => setFilters((current) => ({ ...current, fecha: e.target.value }))}
            />
          </div>
        ) : (
          <>
            <div className="field" style={{ flex: '1 1 155px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
                <span>Desde</span>
                <button
                  type="button"
                  onClick={toggleModoFecha}
                  style={{
                    background: 'none',
                    border: 'none',
                    padding: 0,
                    color: '#2563eb',
                    fontSize: '0.78rem',
                    cursor: 'pointer',
                    textDecoration: 'underline',
                  }}
                >
                  Fecha exacta
                </button>
              </div>
              <input
                type="date"
                value={filters.fecha_desde}
                onChange={(e) => setFilters((current) => ({ ...current, fecha_desde: e.target.value }))}
              />
            </div>

            <label className="field" style={{ flex: '1 1 155px' }}>
              <span>Hasta</span>
              <input
                type="date"
                value={filters.fecha_hasta}
                onChange={(e) => setFilters((current) => ({ ...current, fecha_hasta: e.target.value }))}
              />
            </label>
          </>
        )}

        <div style={{ display: 'flex', gap: '8px' }}>
          <button type="submit" className="button button-primary" disabled={loading}>
            <Search size={16} /> Buscar
          </button>
          <button type="button" className="button" onClick={onReset} disabled={loading}>
            <RotateCcw size={16} /> Limpiar
          </button>
        </div>
      </form>

      {error && <div className="alert alert-error">{error}</div>}
      {!error && !loading && rows.length === 0 && (
        <p className="empty-state">No hay cotizaciones que coincidan con la búsqueda.</p>
      )}

      {rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Referencia</th>
                <th>Operación</th>
                <th>Usuario</th>
                <th>Ruta</th>
                <th>Contenedor</th>
                <th>Peso</th>
                <th>Versión</th>
                <th>Fecha</th>
                <th>Acción</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td><strong>{row.referencia || `#${row.id}`}</strong></td>
                  <td>{row.tipo_operacion || 'Importación'}</td>
                  <td>{row.usuario}</td>
                  <td>{row.ruta}</td>
                  <td>{row.cantidad} × {row.contenedor}</td>
                  <td>{row.peso_toneladas} ton</td>
                  <td>#{row.version_id}</td>
                  <td>{new Date(row.created_at).toLocaleString('es-CL')}</td>
                  <td>
                    <button
                      type="button"
                      className="history-download-btn"
                      disabled={descargandoId === row.id}
                      onClick={() => descargarExcel(row)}
                      title="Descargar cotización en Excel"
                    >
                      <Download size={16} />
                      <span>{descargandoId === row.id ? 'Descargando...' : 'Descargar Excel'}</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}