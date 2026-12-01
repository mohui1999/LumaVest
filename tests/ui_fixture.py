"""Offline UI smoke fixture: python tests/ui_fixture.py (no user DB/model)."""
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

app = FastAPI()
payload = {'market':'us','snapshotDate':'2026-09-13','rows':[
    {'symbol':'DEMO','name':'示例持仓','brokerName':'演示券商','currency':'USD',
     'quantity':3,'avgCost':100,'currentPrice':120,'marketValue':360,'pnl':60,'pnlPct':20}],
    'warnings':['这是隔离测试数据，不会写入你的持仓。']}
preview = {'id':'demo','revision':1,'run_id':'demo','payload':payload,'status':'pending'}

@app.get('/api/backend/portfolio/us/data')
def portfolio(): return {'holdings':[]}

@app.get('/api/backend/market/quote')
def quotes(): return {'data':[]}

@app.get('/api/agent/memories')
def memories(): return {'rows':[]}

@app.get('/api/runs')
def runs(): return {'rows':[{'run_id':'demo','query':'示例图片录入','status':'awaiting_confirmation'}]}

@app.get('/api/agent/runs/demo/replay')
def replay(): return {'events':[
    {'event':'session.start','data':{'sessionId':'demo'}},
    {'event':'run.start','data':{'runId':'demo'}},
    {'event':'approval.request','data':{'preview':preview}}],
    'sessionId':'demo','status':'awaiting_confirmation','resumable':True}

@app.get('/api/agent/previews/demo')
def get_preview(): return preview

app.mount('/', StaticFiles(directory=Path(__file__).resolve().parents[1]/'web/dist',html=True))

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=8766)
