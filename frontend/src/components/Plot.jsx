import Plotly from 'plotly.js-dist-min'
import createPlotlyComponent from 'react-plotly.js/factory'

const PlotlyComponent = createPlotlyComponent(Plotly)

export default function Plot({ data, layout = {}, height = 300, config = {} }) {
  return (
    <PlotlyComponent
      data={data}
      layout={{ autosize: true, height, margin: { l: 50, r: 20, t: 20, b: 45 }, font: { size: 11 }, paper_bgcolor: 'rgba(0,0,0,0)',
        plot_bgcolor: 'rgba(0,0,0,0)', legend: { orientation: 'h', y: -0.2 }, ...layout }}
      config={{ displaylogo: false, responsive: true, ...config }}
      useResizeHandler
      style={{ width: '100%' }}
    />
  )
}
