/** The file name the server chose (Content-Disposition), if any. */
export function filenameFromDisposition(header: string | null | undefined) {
  return header?.match(/filename="([^"]+)"/)?.[1] ?? null
}

/** Save a file the API returned as a blob (responseType: "blob"). */
export function saveResponse(res: unknown, fallbackName: string) {
  const { data, headers } = res as {
    data: Blob
    headers?: Record<string, string>
  }
  const url = URL.createObjectURL(data)
  const a = document.createElement("a")
  a.href = url
  a.download =
    filenameFromDisposition(headers?.["content-disposition"]) || fallbackName
  a.click()
  URL.revokeObjectURL(url)
}
