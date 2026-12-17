/** Starts converting an uploaded file to `target`; resolves with the conversion id. */
export function startConversion(_input: { fileId: string; target: string }): Promise<string> {
  // TODO(#62): submit the conversion through the API.
  return new Promise<string>(() => undefined)
}
