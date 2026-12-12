import { createContext, useContext, useState } from 'react'

const Ctx = createContext(null)
export function AppProvider({ children }) {
  const [locationId, setLocationId] = useState(null)
  const [liveCount, setLiveCount] = useState(0)
  return <Ctx.Provider value={{ locationId, setLocationId, liveCount, setLiveCount }}>{children}</Ctx.Provider>
}
export const useApp = () => useContext(Ctx)
