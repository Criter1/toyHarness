export async function processImage() {
  throw Object.assign(new Error('Image input is unsupported by this text-only benchmark runtime'), {code:'unsupported_input'});
}
