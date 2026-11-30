import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'

export default function App() {
  const [status, setStatus] = useState<string>('checking…')

  const checkApi = () => {
    fetch('/api/health')
      .then((res) => (res.ok ? res.json() : Promise.reject(res.status)))
      .then((data: { status: string }) => setStatus(data.status))
      .catch(() => setStatus('unreachable'))
  }

  useEffect(checkApi, [])

  return (
    <main className="flex min-h-svh flex-col items-center justify-center gap-4 p-6">
      <h1 className="text-4xl font-semibold tracking-tight">convertly</h1>
      <p className="text-muted-foreground">A simple way of converting files.</p>
      <p className="text-sm">
        API: <span className="font-mono">{status}</span>
      </p>
      <Button variant="outline" onClick={checkApi}>
        Check again
      </Button>
    </main>
  )
}
