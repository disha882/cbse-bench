from pathlib import Path
V2 = Path('data/recovery/ea465_v7_missing_candidates_20261223_v2')
man = __import__('json').loads((V2/'recovery_manifest.json').read_text(encoding='utf-8'))

flags = {
 'gemini-3.5-flash-lite': ('gemini','gemini-3.5-flash-lite','data/quota_state.json','--confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000'),
 'gemma-4-26b': ('gemini','gemma-4-26b-a4b-it','data/quota_state.json','--confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000'),
 'glm-4.7-flash': ('cloudflare','@cf/zai-org/glm-4.7-flash','data/quota_state.json','--confirm-workers-free'),
 'gpt-oss-120b': ('groq','openai/gpt-oss-120b','data/quota_state_groq.json','--confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000'),
 'gpt-oss-20b': ('groq','openai/gpt-oss-20b','data/quota_state_groq.json','--confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000'),
 'minimax-m3.1-flash': ('nvidia','minimaxai/minimax-m3.1-flash','data/quota_state_nvidia.json','--confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000'),
 'mistral-small-3.1': ('cloudflare','@cf/mistralai/mistral-small-3.1-24b-instruct','data/quota_state.json','--confirm-workers-free'),
 'nemotron-lightning': ('nvidia','nvidia/nemotron-3.5-lightning-30b-a3b','data/quota_state_nvidia.json','--confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000'),
}

lines = ['# EA-465 V7 missing-candidate generation (v2, main only, held-out excluded)','',
'Free-tier precondition: confirm each provider account is actually on its free tier with billing disabled/free-plan enforcement. Do not use paid fallback.',
'First pass: run the command as written. Resume after interruption with the same command plus `--retry-failed --retry-truncated` (only this new recovery output is touched).',
'Recovered answers remain an isolated overlay until candidate reconciliation creates a new versioned manifest; do not edit the pinned V7 manifest.',
'']

for run in man['runs']:
    model = run['model_key']
    prov,model_id,quota,extra = flags[model]
    bench = run['benchmark']
    outdir = run['output_dir']
    n = len(run['question_ids'])
    lines.append(f'## {model} / main ({n})')
    lines.append('')
    lines.append('First pass:')
    lines.append('```powershell')
    lines.append(f'python -B run_model.py --provider {prov} --model "{model_id}" --benchmark "{bench}" --out-dir "{outdir}" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "{quota}" {extra}')
    lines.append('```')
    lines.append('')
    lines.append('Resume failed/truncated only:')
    lines.append('```powershell')
    lines.append(f'python -B run_model.py --provider {prov} --model "{model_id}" --benchmark "{bench}" --out-dir "{outdir}" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "{quota}" {extra} --retry-failed --retry-truncated')
    lines.append('```')
    lines.append('')

(V2/'commands.md').write_text('\n'.join(lines), encoding='utf-8')
print('commands.md written')
