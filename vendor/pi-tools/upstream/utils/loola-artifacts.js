// Captures requested search/list results before display truncation; native result limits remain intact.
import { createOutputFileStream } from './output-files.js';
let output;
export function recordOutput(text) {
  output ??= createOutputFileStream('pi-output', '.txt');
  output.write(text);
}
export async function finishOutput() {
  if (!output) return null;
  const result = await output.close();
  if (result.kind !== 'saved') throw Object.assign(new Error(result.error), {code:'artifact_write_failed'});
  return result.path;
}
