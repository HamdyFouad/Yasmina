import * as React from 'react'
import { useQuery } from '@tanstack/react-query'

import { BRAND_TAGLINE, BRANDING_QUERY_KEY, customLogoUrl, fetchBranding } from '@/lib/branding-api'
import { cn } from '@/lib/utils'

export function useBranding() {
  return useQuery({
    queryKey: BRANDING_QUERY_KEY,
    queryFn: fetchBranding,
    staleTime: 30_000,
    retry: false,
  })
}

export function BrandMark({
  className,
  logoClassName,
}: {
  className?: string
  logoClassName?: string
}) {
  const branding = useBranding()
  const logoUrl = customLogoUrl(branding.data)
  const [failedLogoUrl, setFailedLogoUrl] = React.useState<string | null>(null)
  const showCustomLogo = logoUrl !== null && failedLogoUrl !== logoUrl
  if (showCustomLogo) {
    return (
      <span
        className={cn(
          'inline-flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-lg',
          className,
        )}
      >
        <img
          src={logoUrl}
          alt=""
          data-brand-logo="custom"
          className={cn('h-full w-full object-contain', logoClassName)}
          onError={() => setFailedLogoUrl(logoUrl)}
        />
      </span>
    )
  }
  return (
    <span
      className={cn(
        'inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm',
        className,
      )}
      aria-hidden="true"
    >
      <svg viewBox="0 0 24 24" fill="none" className="h-5 w-5">
        <path
          d="M5 4l7 8.2L19 4"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M12 12.2V20"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
        />
      </svg>
    </span>
  )
}

export function BrandWordmark({ className }: { className?: string }) {
  return (
    <div className={cn('flex items-center gap-2.5', className)}>
      <BrandMark />
      <div className="leading-tight">
        <div className="text-sm font-semibold tracking-tight">Yasmina</div>
        <div className="text-[11px] font-medium text-muted-foreground">{BRAND_TAGLINE}</div>
      </div>
    </div>
  )
}
