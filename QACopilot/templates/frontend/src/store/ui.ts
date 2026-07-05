import { create } from 'zustand'
import type { RunStatus } from '@/lib/types'

export interface Toast {
  id: string
  type: 'success' | 'error' | 'info'
  message: string
}

interface UIStore {
  // Run list filters
  statusFilter: RunStatus | 'all'
  serviceFilter: string
  searchQuery: string
  setStatusFilter: (s: RunStatus | 'all') => void
  setServiceFilter: (s: string) => void
  setSearchQuery: (s: string) => void

  // Toasts
  toasts: Toast[]
  addToast: (t: Omit<Toast, 'id'>) => void
  dismissToast: (id: string) => void
}

let toastId = 0

export const useUIStore = create<UIStore>((set) => ({
  statusFilter: 'all',
  serviceFilter: '',
  searchQuery: '',
  setStatusFilter: (statusFilter) => set({ statusFilter }),
  setServiceFilter: (serviceFilter) => set({ serviceFilter }),
  setSearchQuery: (searchQuery) => set({ searchQuery }),

  toasts: [],
  addToast: (t) => {
    const id = String(++toastId)
    set((s) => ({ toasts: [...s.toasts, { ...t, id }] }))
    setTimeout(() => set((s) => ({ toasts: s.toasts.filter((x) => x.id !== id) })), 4000)
  },
  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}))
