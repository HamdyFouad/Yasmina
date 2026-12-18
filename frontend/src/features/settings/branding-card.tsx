import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, RotateCcw, Upload } from 'lucide-react'
import { toast } from 'sonner'

import { BrandMark, useBranding } from '@/components/brand'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { apiErrorMessage } from '@/lib/api-error'
import {
  BRANDING_QUERY_KEY,
  type BrandingInfo,
  customLogoUrl,
  resetBrandingLogo,
  uploadBrandingLogo,
} from '@/lib/branding-api'

const MAX_LOGO_BYTES = 2 * 1024 * 1024
const ALLOWED_MIME_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/svg+xml',
])
const ALLOWED_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.svg'])

function validateSelectedFile(file: File | null): string | null {
  if (file === null) {
    return 'Choose a logo file to upload.'
  }
  if (file.size === 0) {
    return 'The selected logo file is empty.'
  }
  if (file.size > MAX_LOGO_BYTES) {
    return 'Logo file must be 2 MB or smaller.'
  }
  const extension = file.name.includes('.')
    ? `.${file.name.split('.').pop()?.toLowerCase() ?? ''}`
    : ''
  if (!ALLOWED_EXTENSIONS.has(extension)) {
    return 'Use a PNG, JPG, WebP or SVG logo file.'
  }
  if (file.type && !ALLOWED_MIME_TYPES.has(file.type.toLowerCase())) {
    return 'Use a PNG, JPG, WebP or SVG logo file.'
  }
  return null
}

export function BrandingCard() {
  const queryClient = useQueryClient()
  const branding = useBranding()
  const fileInputRef = React.useRef<HTMLInputElement>(null)
  const [file, setFile] = React.useState<File | null>(null)
  const [fieldError, setFieldError] = React.useState<string | null>(null)
  const [announcement, setAnnouncement] = React.useState('')

  const storeBranding = (next: BrandingInfo): void => {
    queryClient.setQueryData(BRANDING_QUERY_KEY, next)
    void queryClient.invalidateQueries({ queryKey: BRANDING_QUERY_KEY })
  }

  const upload = useMutation({
    mutationFn: uploadBrandingLogo,
    onSuccess: (next) => {
      storeBranding(next)
      setFile(null)
      setFieldError(null)
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
      setAnnouncement('Custom logo uploaded and applied.')
      toast.success('Logo updated', { description: 'The new logo is now used across the workspace.' })
    },
  })

  const reset = useMutation({
    mutationFn: resetBrandingLogo,
    onSuccess: (next) => {
      storeBranding(next)
      setAnnouncement('Logo reset to the default mark.')
      toast.success('Logo reset to default')
    },
  })

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const nextFile = event.target.files?.[0] ?? null
    setFile(nextFile)
    setFieldError(nextFile === null ? null : validateSelectedFile(nextFile))
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (upload.isPending) {
      return
    }
    const validationError = validateSelectedFile(file)
    if (validationError !== null || file === null) {
      setFieldError(validationError)
      fileInputRef.current?.focus()
      return
    }
    setFieldError(null)
    upload.mutate(file)
  }

  const logoUrl = customLogoUrl(branding.data)
  const hasCustomLogo = branding.data?.has_custom_logo === true && logoUrl !== null

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Branding</CardTitle>
        <CardDescription>
          Upload a custom logo for the sidebar, top bar, sign-in screens and supported PDF headers.
          PNG, JPG, WebP or SVG up to 2 MB.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="flex flex-wrap items-center gap-4 rounded-md border border-border bg-muted/30 p-3">
          {hasCustomLogo ? (
            <img
              src={logoUrl}
              alt="Current custom workspace logo"
              data-branding-preview="custom"
              className="h-12 w-12 rounded-lg object-contain"
            />
          ) : (
            <BrandMark />
          )}
          <div className="space-y-0.5 text-sm">
            <div className="font-medium">
              {hasCustomLogo ? 'Custom logo active' : 'Default Yasmina mark active'}
            </div>
            <div className="text-xs text-muted-foreground">
              {hasCustomLogo && branding.data?.filename
                ? branding.data.filename
                : 'Upload a file to replace the default mark.'}
            </div>
          </div>
        </div>

        <form
          className="space-y-3"
          noValidate
          aria-labelledby="branding-card-heading"
          onSubmit={handleSubmit}
        >
          <span id="branding-card-heading" className="sr-only">
            Branding logo upload
          </span>
          <div className="space-y-1.5">
            <Label htmlFor="brand-logo-file">Logo file</Label>
            <p id="brand-logo-help" className="text-xs text-muted-foreground">
              Accepted formats: PNG, JPG, WebP or SVG. Maximum size: 2 MB.
            </p>
            <Input
              id="brand-logo-file"
              ref={fileInputRef}
              name="logo"
              type="file"
              accept="image/png,image/jpeg,image/webp,image/svg+xml,.png,.jpg,.jpeg,.webp,.svg"
              className="h-auto py-1.5 file:mr-3 file:rounded file:border-0 file:bg-muted file:px-2 file:py-1 file:text-xs file:font-medium"
              disabled={upload.isPending}
              aria-invalid={fieldError !== null ? true : undefined}
              aria-describedby={
                fieldError !== null ? 'brand-logo-help brand-logo-error' : 'brand-logo-help'
              }
              onChange={handleFileChange}
            />
            {fieldError !== null ? (
              <p id="brand-logo-error" role="alert" className="text-xs text-destructive">
                {fieldError}
              </p>
            ) : null}
          </div>

          {upload.isError ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm text-destructive"
            >
              {apiErrorMessage(upload.error)}
            </p>
          ) : null}
          {reset.isError ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm text-destructive"
            >
              {apiErrorMessage(reset.error)}
            </p>
          ) : null}

          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={upload.isPending}>
              {upload.isPending ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Upload aria-hidden="true" />
              )}
              Upload Logo
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={reset.isPending || !hasCustomLogo}
              onClick={() => reset.mutate()}
            >
              {reset.isPending ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <RotateCcw aria-hidden="true" />
              )}
              Reset to default
            </Button>
          </div>
          <p role="status" aria-live="polite" className="sr-only">
            {announcement}
          </p>
        </form>
      </CardContent>
    </Card>
  )
}
