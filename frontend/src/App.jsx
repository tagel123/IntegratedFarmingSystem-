import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import { auth } from './lib/api'
import { AppProvider } from './lib/context'
import Admin from './pages/Admin'
import DataManagement from './pages/DataManagement'
import Irrigation from './pages/Irrigation'
import Login from './pages/Login'
import MapPage from './pages/MapPage'
import Overview from './pages/Overview'
import Products from './pages/Products'
import RemoteSensing from './pages/RemoteSensing'
import YieldPage from './pages/YieldPage'

function Protected({ children }) {
  return auth.token ? children : <Navigate to="/login" replace />
}

export default function App() {
  return (
    <AppProvider>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route element={<Protected><Layout /></Protected>}>
          <Route index element={<Overview />} />
          <Route path="map" element={<MapPage />} />
          <Route path="irrigation" element={<Irrigation />} />
          <Route path="yield" element={<YieldPage />} />
          <Route path="remote-sensing" element={<RemoteSensing />} />
          <Route path="data" element={<DataManagement />} />
          <Route path="products" element={<Products />} />
          <Route path="admin" element={<Admin />} />
        </Route>
        <Route path="*" element={<Navigate to="/" />} />
      </Routes>
    </AppProvider>
  )
}
