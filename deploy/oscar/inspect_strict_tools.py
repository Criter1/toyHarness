"""Read-only inspection of the installed serving package, with no inference/imports of vLLM."""
import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
base=Path('/usr/local/lib/python3.12/dist-packages')
files={
 'parser_alias':'vllm/tool_parsers/__init__.py',
 'qwen_parser':'vllm/tool_parsers/qwen3_engine_tool_parser.py',
 'base_parser':'vllm/tool_parsers/abstract_tool_parser.py',
 'structural_registry':'vllm/tool_parsers/structural_tag_registry.py',
 'environment':'vllm/envs.py',
 'xgrammar_builder':'xgrammar/builtin_structural_tag.py',
 'triggered_format':'xgrammar/structural_tag.py',
}
needles={
 'parser_alias':['"qwen3_coder":'],
 'qwen_parser':['class Qwen3EngineToolParser','structural_tag_model'],
 'base_parser':['def get_structural_tag','if not envs.VLLM_ENFORCE_STRICT_TOOL_CALLING'],
 'structural_registry':['if tool_choice == "auto" and not _any_tool_strict(tools):'],
 'environment':['"VLLM_ENFORCE_STRICT_TOOL_CALLING": lambda:'],
 'triggered_format':['class TriggeredTagsFormat'],
 'xgrammar_builder':['@register_model_structural_tag("qwen_3_coder")','TOOL_CALL_TRIGGER = "<tool_call>\\n<function="','begin=f"{TOOL_CALL_BEGIN_PREFIX}{name}{TOOL_CALL_BEGIN_SUFFIX}",'],
}
result={'captured_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'vllm_version':importlib.metadata.version('vllm'),'xgrammar_version':importlib.metadata.version('xgrammar'),'files':{}}
for label,relative in files.items():
 path=base/relative;data=path.read_bytes();lines=data.decode().splitlines()
 snippets=[]
 for index,line in enumerate(lines):
  if label=='xgrammar_builder' and not 950<=index<=1075: continue
  if any(needle in line for needle in needles[label]): snippets.append({'line':index+1,'text':'\n'.join(lines[index:index+4])})
 result['files'][label]={'path':str(path),'sha256':hashlib.sha256(data).hexdigest(),'snippets':snippets}
key='VLLM_ENFORCE_STRICT_TOOL_CALLING'
process_env={}
for entry in Path('/proc/1/environ').read_bytes().split(b'\0'):
 name,sep,value=entry.partition(b'=')
 if name.decode(errors='replace')==key: process_env[key]=value.decode(errors='replace')
result['api_process_strict_environment_override']=process_env.get(key)
result['effective_default_when_unset']=True
print(json.dumps(result,indent=2))
