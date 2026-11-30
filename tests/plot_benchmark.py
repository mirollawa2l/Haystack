"""Generate report-ready figures from measured benchmark CSV (requires matplotlib)."""
import argparse,csv,statistics
from pathlib import Path
import matplotlib.pyplot as plt

p=argparse.ArgumentParser();p.add_argument('--out',default='benchmark_results');a=p.parse_args()
out=Path(a.out)
with (out/'summary.csv').open(newline='',encoding='utf-8') as f: rows=list(csv.DictReader(f))
if not rows or any(r['valid']!='True' for r in rows): raise SystemExit('Inspect invalid or missing benchmark phases before plotting.')
phases=['cold','warm','cache_unavailable']; labels=['Cold cache','Warm cache','Cache unavailable']
def vals(key):
    return [statistics.median(float(r[key]) for r in rows if r['phase']==phase) for phase in phases]
def chart(key,title,ylabel,name):
    fig,ax=plt.subplots(figsize=(7,4.2)); bars=ax.bar(labels,vals(key));ax.bar_label(bars,fmt='%.2f',padding=3);ax.set_title(title);ax.set_ylabel(ylabel);ax.set_ylim(0,max(vals(key))*1.2 or 1);ax.grid(axis='y',alpha=.2);fig.tight_layout();fig.savefig(out/name,dpi=200);plt.close(fig)
fig,ax=plt.subplots(figsize=(7,4.2));x=range(3); b1=ax.bar([i-.18 for i in x],vals('p50_ms'),.36,label='p50');b2=ax.bar([i+.18 for i in x],vals('p99_ms'),.36,label='p99');ax.set_xticks(list(x),labels);ax.bar_label(b1,fmt='%.1f',padding=3);ax.bar_label(b2,fmt='%.1f',padding=3);ax.set_ylim(0,max(vals('p99_ms'))*1.2 or 1);ax.set_ylabel('Client latency (ms)');ax.set_title('Read latency by cache condition');ax.legend();ax.grid(axis='y',alpha=.2);fig.tight_layout();fig.savefig(out/'latency.png',dpi=200);plt.close(fig)
chart('cache_hit_pct','Photo cache hit rate','Hit rate (%)','cache_hit_rate.png')
chart('disk_ops_per_read','Store pread calls per successful read','Calls / read','disk_ops.png')
chart('throughput_rps','Successful read throughput','Reads / second','throughput.png')
print('Saved four graphs. With multiple trials, bars show median of per-trial statistics (not pooled percentiles).')
