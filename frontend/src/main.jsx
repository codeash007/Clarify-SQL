import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './index.css'

// Progressive-enhancement fallback for <dialog closedby="any"> in browsers lacking native support
if (typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)) {
  const isOutside = (e, dialog) => {
    const r = dialog.getBoundingClientRect()
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom
  }
  document.addEventListener('pointerdown', (e) => {
    const dialog = e.target.closest?.('dialog[closedby="any"]')
    if (dialog && isOutside(e, dialog)) dialog.dataset.pressedOutside = '1'
  })
  document.addEventListener('pointerup', (e) => {
    const dialog = e.target.closest?.('dialog[closedby="any"]')
    if (dialog && dialog.dataset.pressedOutside === '1') {
      delete dialog.dataset.pressedOutside
      if (isOutside(e, dialog)) dialog.close()
    }
  })
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>
)
