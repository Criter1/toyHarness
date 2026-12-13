#!/usr/bin/env node
// One request per process. The harness runs this executable INSIDE its task container.
import { stat, copyFile, chmod } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { Check } from 'typebox/value';
let byteLimit = 16384, lineLimit = 400;
let request, timer, controller;
const artifacts = [];
const fail = (code, message) => Object.assign(new Error(message), {code});
function classify(error) {
  if (controller?.signal.aborted || /timed out|timeout:|Operation aborted/i.test(error.message)) return 'tool_timeout';
  if (error instanceof TypeError || error instanceof ReferenceError || String(error.code || '').startsWith('ERR_')) return 'infrastructure_error';
  if (['ENOSPC','EIO','ENOMEM','EMFILE','artifact_write_failed'].includes(error.code)) return 'infrastructure_error';
  if (error.code && ['invalid_request','invalid_arguments','unknown_tool','tool_unavailable','unsupported_input'].includes(error.code)) return error.code;
  if (error.code === 'ENOENT' || /not found|does not exist|no such file/i.test(error.message)) return 'path_not_found';
  if (/multiple occurrences|Could not find|overlap|unique|match/i.test(error.message) && request?.name === 'edit') return 'edit_match_error';
  if (error.code === 'EACCES' || error.code === 'EPERM') return 'permission_denied';
  return 'tool_error';
}
async function bound(result) {
  const {writeOutputFile} = await import('./upstream/utils/output-files.js');
  result.artifacts = artifacts;
  const fits = value => Buffer.byteLength(JSON.stringify(value)) + 1 <= byteLimit &&
    (value.content || []).reduce((n,c) => n + (c.text || '').split('\n').length, 0) <= lineLimit;
  if (fits(result)) return result;
  const path = await writeOutputFile('pi-result', '.json', JSON.stringify(result));
  artifacts.push({path,kind:'full_result'});
  const text = (result.content || []).map(c => c.text || '').join('\n');
  const marker = `[Truncated; full result: ${path}]`;
  const candidate = {content:[{type:'text',text:''}],isError:!!result.isError,artifacts};
  if (result.error) candidate.error = {...result.error,message:result.error.message.slice(0,180)};
  const preview = text.split('\n').slice(0,Math.max(0,lineLimit-1)).join('\n');
  let low=0, high=preview.length;
  while (low < high) {
    const mid=Math.ceil((low+high)/2);
    candidate.content[0].text = preview.slice(0,mid) + (mid ? '\n' : '') + marker;
    if (fits(candidate)) low=mid; else high=mid-1;
  }
  candidate.content[0].text = preview.slice(0,low) + (low ? '\n' : '') + marker;
  return candidate;
}
async function main() {
  let input='';
  for await (const chunk of process.stdin) input += chunk;
  try { request=JSON.parse(input); } catch { throw fail('invalid_request','Expected a JSON request on stdin'); }
  if (!request || typeof request !== 'object') throw fail('invalid_request','Request must be an object');
  byteLimit=request.max_output_bytes ?? 16384; lineLimit=request.max_output_lines ?? 400;
  if (!Number.isInteger(byteLimit) || byteLimit < 1024 || byteLimit > 16384 || !Number.isInteger(lineLimit) || lineLimit < 1 || lineLimit > 400) {
    byteLimit=16384;lineLimit=400;
    throw fail('invalid_request','Output budgets must be 1024..16384 bytes and 1..400 lines');
  }
  process.env.LOOLA_MAX_OUTPUT_BYTES=String(byteLimit);
  process.env.LOOLA_MAX_OUTPUT_LINES=String(lineLimit);
  const definitions=Object.create(null);
  for (const name of ['read','edit','write','bash','grep','find','ls']) {
    const module=await import(`./upstream/core/tools/${name}.js`);
    const factory=module[`create${name[0].toUpperCase()+name.slice(1)}ToolDefinition`];
    definitions[name]=factory(request.cwd || process.cwd(), {exposeSessionEnvironment:false});
  }
  // This adapter intentionally does not support multimodal input or pi-specific environment hints.
  definitions.read.description=definitions.read.description.replace(/Supports[^.]*images[^.]*\./gi,'Text files only. Image input is unsupported.').replace('Images are sent as attachments. ', '');
  definitions.bash.promptGuidelines=[];
  if (request.action === 'catalog') return {tools:Object.values(definitions).map(({name,description,parameters,promptGuidelines})=>({name,description,parameters,...(promptGuidelines ? {promptGuidelines} : {})}))};
  if (request.action !== 'invoke') throw fail('invalid_request','Unknown action');
  const tool=definitions[request.name];
  if (!tool) throw fail('unknown_tool',`Unknown tool: ${request.name}`);
  if (typeof request.cwd !== 'string' || !(await stat(request.cwd)).isDirectory()) throw fail('invalid_request','cwd must name an existing directory inside the task container');
  let args=request.args;
  if (tool.prepareArguments) {
    try { args=tool.prepareArguments(args); } catch (error) { throw fail("invalid_arguments", error.message); }
  }
  if (!Check(tool.parameters,args)) throw fail('invalid_arguments',`Arguments do not match the ${request.name} schema`);
  const timeout=request.timeout_seconds ?? 120;
  if (!Number.isFinite(timeout) || timeout<=0 || timeout>3600) throw fail('invalid_request','timeout_seconds must be >0 and <=3600');
  if (request.name === 'bash') args={...args,timeout:Math.min(args.timeout ?? timeout,timeout)};
  controller=new AbortController(); timer=setTimeout(()=>controller.abort(),timeout*1000);
  for (const signal of ['SIGTERM','SIGINT']) process.once(signal,()=>controller.abort());
  let result;
  const {finishOutput}=await import('./upstream/utils/loola-artifacts.js');
  try { result=await tool.execute(randomUUID(),args,controller.signal,undefined,{cwd:request.cwd}); }
  finally {
    clearTimeout(timer);
    const path=await finishOutput();
    if (path) artifacts.push({path,kind:'requested_output'});
    const {completedOutputFiles}=await import('./upstream/utils/output-files.js');
    for (const saved of completedOutputFiles) if (!artifacts.some(a=>a.path===saved)) artifacts.push({path:saved,kind:'full_output'});
  }
  const fullOutput=result.details?.fullOutputPath || result.structuredContent?.full_output_path;
  if (fullOutput && !artifacts.some(a=>a.path===fullOutput)) artifacts.push({path:fullOutput,kind:'full_output'});
  if (result.details?.fullOutputError || result.structuredContent?.full_output_error) throw fail('artifact_write_failed','Full output could not be persisted');
  if (request.name==='read' && result.details?.truncation?.truncated) {
    const {resolveReadPathAsync}=await import('./upstream/core/tools/path-utils.js');
    const {writeOutputFile}=await import('./upstream/utils/output-files.js');
    const path=await writeOutputFile('pi-source','.txt','');
    await copyFile(await resolveReadPathAsync(args.path,request.cwd),path); await chmod(path,0o600);
    artifacts.push({path,kind:'full_source'});
  }
  // Avoid duplicating shell output in both content and structuredContent; keep exit/performance facts.
  if (result.structuredContent) { const {output,...metadata}=result.structuredContent;result.structuredContent=metadata; }
  result.isError=!!result.isError;
  if (result.isError) result.error={code:'tool_exit_error',message:`Command exited with code ${result.structuredContent?.exit_code}`,retryable:false};
  return await bound(result);
}
try { process.stdout.write(JSON.stringify(await main())+'\n'); }
catch (error) {
  clearTimeout(timer);
  const code=classify(error);
  const result={content:[{type:'text',text:error.message}],isError:true,error:{code,message:error.message,retryable:false}};
  try { process.stdout.write(JSON.stringify(await bound(result))+'\n'); }
  catch { process.stdout.write(JSON.stringify({isError:true,error:{code:'infrastructure_error',message:'Cannot persist or serialize tool result',retryable:false}})+'\n'); }
}
