import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { snapshotQuery } from '@/hooks/useConversionEvents'
import { $api } from '@/lib/api/client'
import type { RestoredConversion } from '@/lib/converter/types'

/**
 * Conversions of this session the workspace has no file for, e.g. ones started before a reload:
 * the stream's `snapshot`, named after their source files. A conversion whose source file has
 * expired is left out, since there is no name to show.
 */
export function useRestoredConversions(): RestoredConversion[] {
  const { data: conversions } = useQuery(snapshotQuery)
  const fileIds = useMemo(
    () => [...new Set(conversions?.map((conversion) => conversion.source.file_id))],
    [conversions],
  )
  // The snapshot holds at most 100 conversions, so one page of 100 has every source file.
  const { data: files } = $api.useQuery(
    'get',
    '/api/v1/files',
    { params: { query: { id: fileIds, limit: 100 } } },
    { enabled: fileIds.length > 0 },
  )
  return useMemo(() => {
    const names = new Map(files?.items.map((file) => [file.id, file.name]))
    return (conversions ?? []).flatMap((conversion) => {
      const name = names.get(conversion.source.file_id)
      return name === undefined
        ? []
        : [
            {
              conversionId: conversion.id,
              fileId: conversion.source.file_id,
              name,
              target: conversion.target,
            },
          ]
    })
  }, [conversions, files])
}
