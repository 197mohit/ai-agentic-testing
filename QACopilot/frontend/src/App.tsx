import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Layout } from '@/components/layout/Layout'
import { Dashboard } from '@/pages/Dashboard'
import { Runs } from '@/pages/Runs'
import { RunDetail } from '@/pages/RunDetail'
import { Batches } from '@/pages/Batches'
import { BatchDetail } from '@/pages/BatchDetail'
import { Dlq } from '@/pages/Dlq'
import { Deployments } from '@/pages/Deployments'
import { Agents } from '@/pages/Agents'
import { KafkaEvents } from '@/pages/KafkaEvents'
import { Reports } from '@/pages/Reports'
import { Settings } from '@/pages/Settings'
import { GoldenTestReview } from '@/pages/GoldenTestReview'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename="/ui">
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="runs" element={<Runs />} />
            <Route path="runs/:runId" element={<RunDetail />} />
            <Route path="batches" element={<Batches />} />
            <Route path="batches/:batchId" element={<BatchDetail />} />
            <Route path="dlq" element={<Dlq />} />
            <Route path="deployments" element={<Deployments />} />
            <Route path="agents" element={<Agents />} />
            <Route path="kafka" element={<KafkaEvents />} />
            <Route path="reports" element={<Reports />} />
            <Route path="settings" element={<Settings />} />
            <Route path="knowledge" element={<GoldenTestReview />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
