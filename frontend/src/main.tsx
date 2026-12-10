import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes, useParams } from 'react-router-dom'
import './styles.css'
import { NotFound, SiteHeader } from './ui/studio-ui'
import { LobbyPage } from './pages/LobbyPage'
import { CreatePage, LineupPage } from './pages/SetupPages'
import { RoomPage } from './pages/RoomPage'

function RoomRoute({ preview }: { preview?: boolean }) {
  const { id } = useParams()
  if (!id) return <NotFound />
  return preview ? <LineupPage key={id} id={id} /> : <RoomPage key={id} id={id} />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <SiteHeader />
      <Routes>
        <Route path="/" element={<LobbyPage />} />
        <Route path="/discussions/new" element={<CreatePage />} />
        <Route path="/discussions/:id/confirm" element={<RoomRoute preview />} />
        <Route path="/discussions/:id" element={<RoomRoute />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </BrowserRouter>
  </StrictMode>,
)
