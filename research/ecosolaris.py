"""Execute from repo root with python research/run.py. Output directory is separate from source."""
import sys,json,importlib.metadata as meta
from pathlib import Path
import os
import pandas as pd
import numpy as np
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
"""Daily LUKK 10 m hindcast. Rounded hourly MAEs are the only hourly errors archived."""
import numpy as np
import pandas as pd


def weights(x,y):
    grid=np.array([[i,j,20-i-j] for i in range(21) for j in range(21-i)])/20
    return grid[np.argmin(abs(x@grid.T-y[:,None]).sum(0))]

def benchmark(a):
    a=a.sort_index()
    assert a.index.is_unique and a[['e','g','i','obs']].notna().all().all()
    x=a[['e','g','i']].to_numpy(); y=a.obs.to_numpy()
    assert (x>=0).all() and (y>=0).all()
    rows=[]
    for j in range(28,len(x)):
        # Historical replication assumes yesterday is complete. Strict variant ends three days before delivery.
        u,v=x[j-28:j],y[j-28:j]
        w=weights(u,v)
        inv=1/np.maximum(abs(u-v[:,None]).mean(0),1e-6)**2
        e,g,i=x[j]
        rows.append(dict(day=a.index[j],train_start=a.index[j-28],train_end=a.index[j-1],
                         obs=y[j],W01=e,W02=g,W03=i,W04=(e+g)/2,W05=x[j]@w,
                         W06=x[j]@(inv/inv.sum()),equal3=x[j].mean(),we=w[0],wg=w[1],wi=w[2]))
    f=pd.DataFrame(rows)
    assert (f.train_end<f.day).all()
    stats=[]
    for m in ['W01','W02','W03','W04','W05','W06','equal3']:
        err=f[m]-f.obs
        mae=abs(err).mean(); rmse=np.sqrt((err**2).mean())
        h={'W01':'e','W02':'g','W03':'i'}.get(m)
        b=a.iloc[28:]
        hourly=np.average(b['mae_'+h],weights=b['n_'+h]) if h else None
        stats.append(dict(model=m,days=len(err),MAE=mae,RMSE=rmse,Bias=err.mean(),
                          nMAE_pct=100*mae/f.obs.mean(),nRMSE_pct=100*rmse/f.obs.mean(),hourly_MAE_approx=hourly))
    return pd.DataFrame(stats),f

def lag_check(a,lag=3):
    # conservative D-3 availability assumption, no timestamped station vintages
    out=[]
    for j in range(27+lag,len(a)):
        b=a.iloc[j-lag-27:j-lag+1]
        assert len(b)==28 and b.index[-1]<a.index[j-1]
        x=b[['e','g','i']].values
        y=b.obs.values
        z=a.iloc[j][['e','g','i']].values
        inv=1/np.maximum(abs(x-y[:,None]).mean(0),1e-6)**2
        out.append(dict(day=a.index[j],end=b.index[-1],obs=a.obs.iloc[j],W01=z[0],W02=z[1],W04=z[:2].mean(),
                        W05=z@weights(x,y),W06=z@(inv/inv.sum())))
    return pd.DataFrame(out)

"""V90 research calculations. Preserve nulls. No direction correction without measured sector losses."""
import numpy as np
import pandas as pd
import telegram_report as tr
import mdtime

def power(raw,j,site):
    levels=[]
    for name,z in tr.LEVELS:
        v=raw.get(name,[])
        if j<len(v) and v[j] is not None:
            if not 0<=v[j]<=60: return np.nan
            levels.append((z,v[j]*site))
    if len(levels)<2:return np.nan
    u=tr.profile(levels)
    r=np.average([u(z)**3 for z,w in tr.SLICES],weights=[w for z,w in tr.SLICES])**(1/3)
    temp=raw.get('temp',[])
    return tr.pw(r*tr.dens_factor(temp[j] if j<len(temp) else None))

def profiles(fc):
    rows=[]
    for day,f in sorted(fc.items()):
        times=mdtime.utc_hours(day)
        assert f['delivery']==day and f['times']==[t.astimezone(mdtime.TZ).strftime('%H:%M') for t in times]
        issue=pd.Timestamp(f['issued'],tz='Europe/Chisinau')
        assert issue<times[0]
        for j,t in enumerate(times):
            r=dict(day=day,utc=t,issued=f['issued'],late=bool(f.get('late')) or issue.strftime('%H:%M')>='09:30')
            for model in 'egi':
                raw=f.get('raw',{}).get(model,{})
                for s in ([1.05,1.14,1.25] if model=='e' else [1.14]):
                    kw=power(raw,j,s)
                    if np.isfinite(kw):
                        assert 0<=kw<=2000
                        if s==1.14:assert abs(kw-f['kw'][model][j])<=0.051
                    r[model+str(s)]=kw
                r[model]=r[model+'1.14']*.92/1000
                for key in ['dir','temp']:
                    v=raw.get(key,[])
                    r[model+'_'+key]=v[j] if j<len(v) else None
            r['mix']=(r['e']+r['g'])/2
            rows.append(r)
    a=pd.DataFrame(rows)
    assert a.utc.is_unique
    return a

def yearly(j):
    y=np.array([r['mwh'] for r in j['years']])
    a=np.array([j['year_months'][str(t)] for t in range(2001,2026)])
    assert np.max(abs(a.sum(1)-y))<.61
    mu=y.mean(); s=y.std(ddof=1)
    return dict(mean=mu,median=np.median(y),P90_1=mu-1.2816*s,P90_10=mu-1.2816*s/np.sqrt(10),
                empirical_p10=np.percentile(y,10),cf=mu/17532,monthly_mean=a.mean(0).tolist(),
                net_sensitivity={str(k):mu*k/.92 for k in [.88,.92,.96]},archive_site=j['scenarios'])

"""Hourly archive replay. No official imbalance settlement assumed."""
import pandas as pd
import numpy as np
from datetime import date,timedelta
import ropex,mdtime

def markets(fc,op,plans):
    rows=[]
    for day,f in fc.groupby('day'):
        d=date.fromisoformat(day)
        prev=(d-timedelta(days=7))
        if day not in op or prev.isoformat() not in op:continue
        fx=plans.get(day,{}).get('params',{})
        if fx.get('eur_src')!='bnm':continue
        eur=fx['eur_mdl']
        now=ropex.local_day(d); past=ropex.local_day(prev)
        if not now or not past:continue
        if mdtime.local_hours(d)!=mdtime.local_hours(prev):continue
        a=f.copy()
        a['fx']=eur
        a['FIXED_PRICE']=2500.
        a['OPEM_NET']=np.array(op[day])-15*eur
        a['ROPEX_NET']=(np.array(now)-15)*eur
        # decision prices are in native currency, no future FX needed
        a['OPEM_lag']=op[prev.isoformat()]
        a['ROPEX_lag']=past
        a['signal_date']=prev.isoformat()
        rows.append(a)
    z=pd.concat(rows)
    assert (z.signal_date<z.issued.str[:10]).all()
    return z

def imbalance(forecast,commitment,actual,up_cost,down_cost,adjustment=0):
    """Signed physical adjustment must come from an independently feasible dispatch."""
    dev=actual-commitment
    cost=lambda d:np.maximum(d,0)*up_cost+np.maximum(-d,0)*down_cost
    return dict(forecast=forecast,commitment=commitment,actual=actual,positive=np.maximum(dev,0),
                negative=np.maximum(-dev,0),cost=cost(dev),avoided_volume=abs(dev)-abs(dev+adjustment),
                avoided_cost=cost(dev)-cost(dev+adjustment),forecast_value=cost(dev)-cost(actual-forecast))

"""Simulation only. Hourly MWh, usable SOC, one charge cycle per local day."""
import numpy as np
import pandas as pd
from scipy.optimize import milp,Bounds,LinearConstraint
import bess
P,E,L,eta=2.1,5.016*.9,3.96,.88**.5

def solve(w,p,soc=0,budget=E,reserve=None):
    n=len(w); eye=np.eye(n); zero=eye*0; tri=np.tril(np.ones_like(eye))
    cmax=np.minimum(P,w if reserve is None else reserve)
    mat=np.block([[eta*tri,-tri/eta,zero],[eye,zero,-np.diag(cmax)],
                  [zero,eye,P*eye],[-eye,eye,zero]])
    mat=np.vstack([mat,np.r_[np.full(n,eta),np.zeros(2*n)]])
    low=np.r_[np.full(n,-soc),np.full(3*n+1,-np.inf)]
    high=np.r_[np.full(n,E-soc),np.zeros(n),np.full(n,P),L-w,max(budget,0)]
    high[n-1]=-soc
    res=milp(np.r_[p,-p,np.zeros(n)],integrality=np.r_[np.zeros(2*n),np.ones(n)],
             bounds=Bounds(0,np.r_[cmax,np.full(n,P),np.ones(n)]),
             constraints=LinearConstraint(mat,low,high),options={'mip_rel_gap':1e-8})
    if not res.success:raise RuntimeError(res.message)
    return res.x[:n],res.x[n:2*n]

def dispatch(w,p,mode,reserve,wear):
    if mode=='off':return np.zeros(len(w)),np.zeros(len(w))
    if mode=='risk':return solve(w,p,reserve=reserve)
    if mode=='rolling':
        c=[];d=[];soc=0
        for i in range(len(w)):
            a,b=solve(w[i:i+12],p[i:i+12],soc,E-sum(c)*eta)
            c.append(a[0]);d.append(b[0]);soc=max(0,soc+a[0]*eta-b[0]/eta)
        return np.array(c),np.array(d)
    return tuple(map(np.array,bess.plan(w,p,wear=wear)))

def simulations(m):
    daily=[];hours=[]
    modes=[('off','e','FIXED',0),('daily','e','FIXED',0)]
    for market in ['OPEM','ROPEX']:
        modes.extend([('off','e',market,0),('daily','e',market,0),('off','mix',market,0),('daily','mix',market,0)])
    modes.extend([('wear','e','OPEM',v) for v in [100,300,600]]+
                 [(v,'e','OPEM',0) for v in ['risk','multi','rolling']])
    carry=0
    days=[(day,g) for day,g in m.groupby('day') if day<'2026-12-12' and not g.late.any() and
          np.isfinite(g[['e','g','mix','OPEM_NET','ROPEX_NET','OPEM_lag','ROPEX_lag']].to_numpy()).all()]
    for ix,(day,g) in enumerate(days):
        for mode,model,market,wear in modes:
            w=g[model].to_numpy()
            if market=='FIXED':signal=price=g.FIXED_PRICE.to_numpy()
            else:
                signal=g[market+'_lag'].to_numpy()
                price=g[market+'_NET'].to_numpy()
            start=0
            if mode=='multi':
                # Store overnight using only D's archived forecast. Use a four-hour terminal proxy,
                # value carry at D's lagged price median. Reserve discharge room at 2 MW wind.
                start=carry
                contiguous=ix+1<len(days) and (pd.Timestamp(days[ix+1][0])-pd.Timestamp(day)).days==1
                if contiguous:
                    a,b=solve(np.r_[w,np.full(4,2.)],np.r_[signal,np.full(4,np.median(signal))],start,
                              reserve=np.r_[w,np.zeros(4)])
                    c,d=a[:-4],b[:-4]
                else:c,d=solve(w,signal,start)
            else:c,d=dispatch(w,signal,mode,np.minimum(w,g.g.to_numpy()),wear)
            soc=start+np.cumsum(c*eta-d/eta)
            if mode=='multi':carry=np.clip(soc[-1],0,E)
            grid=w-c+d
            loss=c*(1-eta)+d*(1/eta-1)
            tol=2e-5
            assert min(c.min(),d.min(),soc.min(),grid.min())>=-tol and max(c.max(),d.max())<=P+tol
            assert max(c-w)<=tol and max(c*d)<tol and max(grid)<=L+tol and max(soc)<=E+tol
            assert c.sum()*eta<=E+tol and abs(sum(w)-sum(grid)-sum(loss)-soc[-1]+start)<tol
            if mode!='multi':assert abs(soc[-1])<tol
            inc=(d-c)@price
            spread=0 if market=='FIXED' else g.fx.iloc[0]*15
            label=f'{market}_{model}_{mode}_{wear}'
            daily.append(dict(day=day,scenario=label,wind_MWh=sum(w),charge=sum(c),discharge=sum(d),
                         losses=sum(loss),start_SOC=start,end_SOC=soc[-1],end_pct=100*soc[-1]/E,
                         grid=sum(grid),gross_MDL=grid@(price+spread),sales_after_fee=grid@price,
                         incremental_MDL=inc,degradation=wear*sum(d),net_MDL=inc-wear*sum(d),
                         EFC=sum(c)*eta/E,violations=int(sum(grid>L+tol))))
            hours.append(pd.DataFrame(dict(utc=g.utc,scenario=label,wind=w,charge=c,discharge=d,
                         SOC_MWh=soc,SOC_pct=100*soc/E,grid=grid,settlement_proxy=price,signal=signal)))
    assert abs(carry)<2e-5
    f=pd.DataFrame(daily);h=pd.concat(hours)
    assert np.allclose(f.groupby('scenario').grid.sum(),h.groupby('scenario').grid.sum())
    return f,h

import mdtime
out=Path(os.environ.get('ECO_OUTPUT',root/'research'/'out')).resolve()
out.mkdir(exist_ok=True,parents=True)
def read(p):
    def unique(items):
        if len(dict(items))!=len(items):raise ValueError('duplicate key')
        return dict(items)
    return json.loads((root/p).read_text(encoding='utf8'),object_pairs_hook=unique)
def save(name,obj):
    (out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
def csv(name,f):
    f.to_csv(out/(name+'.csv'),index=False,float_format='%.8f')
def audit():
    src={k:{p.stem:read(p) for p in sorted((root/'data'/k).glob('20*.json'))} for k in ['forecast','prices','ropex','bess']}
    src['accuracy']=read('data/accuracy/days.json')
    info=[]
    for k,unit,kind,tz,stamp in [('accuracy','m/s','LUKK 10 m observation + previous runs','Chisinau','accuracy'),
        ('forecast','kW gross','Open-Meteo forecast','Chisinau',None),('prices','MDL/MWh','OPEM archive','Chisinau','prices'),
        ('ropex','EUR/MWh','OPCOM PT60 archive','Berlin','ropex'),('bess','MWh','simulation','Chisinau','bess')]:
        s=src[k];missing=0;neg=0
        expected=sum(mdtime.hours_in_day(d) for d in pd.date_range(min(s),max(s)))
        for day,a in s.items():
            n=mdtime.hours_in_day(day)
            if k=='accuracy':missing+=n-a['n_obs'];continue
            if k=='forecast':v=a['kw']['e']
            elif k=='bess':v=a['wind']
            else:v=a
            missing+=n-sum(x is not None for x in v)
            neg+=sum(x is not None and x<0 for x in v)
        missing+=expected-sum(mdtime.hours_in_day(d) for d in s)
        info.append(dict(source='data/'+k,unit=unit,kind=kind,zone='Europe/'+tz,start=min(s),end=max(s),days=len(s),
            missing_pct=100*missing/expected,negative=neg,latest_snapshot_local=read(stamp+'.json').get('updated') if stamp else max(a['issued'] for a in s.values())))
    csv('audit',pd.DataFrame(info))
    save('versions.json',{k:meta.version(k) for k in 'numpy pandas scipy scikit-learn matplotlib requests joblib'.split()})
    return src
def run():
    os.chdir(root)
    src=audit()
    a=pd.DataFrame(src['accuracy']).T.sort_index()
    scores,folds=benchmark(a)
    csv('model_comparison',scores);csv('folds',folds);csv('lag3',lag_check(a))
    print(scores.to_string(index=False))
    f=profiles(src['forecast']);csv('power_hourly',f)
    y=yearly(read('annual.json'));save('annual_check.json',y)
    m=markets(f,src['prices'],src['bess']);csv('markets',m)
    b,h=simulations(m);csv('bess_daily',b);csv('bess_hourly',h)
    totals=b.groupby('scenario').sum(numeric_only=True).drop(columns=['start_SOC','end_SOC','end_pct'])
    totals['final_SOC_MWh']=b.groupby('scenario').end_SOC.last()
    totals['final_SOC_pct']=b.groupby('scenario').end_pct.last()
    csv('bess_scenarios',totals.reset_index());print(totals.net_MDL)
    assert np.isnan(power({},0,1.14)) and power({'10m':[0],'100m':[0]},0,1.14)==0
    assert [mdtime.hours_in_day(d) for d in ['2026-03-29','2026-06-01','2026-10-25']]==[23,24,25]
    assert imbalance(1,1,.8,0,100,.1)['avoided_cost']>9.99
    save('model.json',dict(primary='ECMWF',experimental={'ECMWF':.5,'GFS':.5},input='net MWh per hour',missing='null',active=False))
    save('validation_report.json',dict(scenario='simulation',SCADA=False,settlement_verified=False,
          airport_days=len(a),test=len(folds),W07='deferred',missing_ECMWF_raw_hours=int(f.e.isna().sum()),
          days=sorted(b.day.unique()),grid_violations=int(b.violations.sum()),fold_order=True,energy_balance=True,
          annual_source='annual.json aggregates only',timestamped_price_vintages=False,live=False))
    return scores,totals
if __name__=='__main__':run()
