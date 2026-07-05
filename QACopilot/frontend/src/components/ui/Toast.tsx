import { AnimatePresence, motion } from 'framer-motion'
import { X, CheckCircle2, AlertCircle, Info } from 'lucide-react'
import { useUIStore } from '@/store/ui'
import { cn } from '@/lib/utils'

const ICONS = {
  success: CheckCircle2,
  error: AlertCircle,
  info: Info,
}

const STYLES = {
  success: 'bg-emerald-950 border-emerald-800/60 text-emerald-200',
  error:   'bg-red-950 border-red-800/60 text-red-200',
  info:    'bg-[#111114] border-[#33333d] text-[#f0f0f3]',
}

export function ToastContainer() {
  const { toasts, dismissToast } = useUIStore()
  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 pointer-events-none">
      <AnimatePresence>
        {toasts.map((t) => {
          const Icon = ICONS[t.type]
          return (
            <motion.div
              key={t.id}
              initial={{ opacity: 0, y: 8, scale: 0.97 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, scale: 0.97 }}
              transition={{ duration: 0.15 }}
              className={cn(
                'pointer-events-auto flex items-center gap-3 px-4 py-3 rounded-xl border',
                'shadow-xl text-sm min-w-[280px] max-w-sm',
                STYLES[t.type],
              )}
            >
              <Icon size={15} className="flex-shrink-0" />
              <span className="flex-1">{t.message}</span>
              <button onClick={() => dismissToast(t.id)} className="flex-shrink-0 opacity-60 hover:opacity-100">
                <X size={13} />
              </button>
            </motion.div>
          )
        })}
      </AnimatePresence>
    </div>
  )
}
