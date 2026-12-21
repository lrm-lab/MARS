import {createContext, useContext, useState, type ReactNode} from 'react'

// Keep navigation hints in this mounted workspace only. Never cache API
// results here. A returning panel must read and authorize its target again.
const Positions = createContext<Map<string, unknown> | null>(null)

export function ReturnPosition({children}:{children:ReactNode}) {
  const [positions] = useState(() => new Map<string, unknown>())
  return <Positions.Provider value={positions}>{children}</Positions.Provider>
}

export function useReturnPosition() {
  const positions = useContext(Positions)
  if (!positions) throw new Error('Missing return position context')
  return positions
}
