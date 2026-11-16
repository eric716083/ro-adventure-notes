# -*- coding: utf-8 -*-
"""RO 冒險筆記 v1 — offline encrypted Windows desktop manager."""
import os, sys, json, base64, secrets, shutil, csv, io, copy, traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from datetime import datetime, timedelta
from PIL import Image, ImageTk, ImageGrab
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

APP = 'RO 冒險筆記'
VERSION = 'v2.4 可攜版'

def portable_base():
    """回傳程式所在資料夾：打包成 exe 時是 exe 的位置，否則是 ro_notes.py 的位置。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def legacy_vault_path():
    """回傳舊版（安裝版）資料檔的位置：%LOCALAPPDATA%\\ROAdventureNotes\\vault.roenc。"""
    return Path(os.getenv('LOCALAPPDATA') or Path.home()) / 'ROAdventureNotes' / 'vault.roenc'

# 可攜版：所有資料都放在程式旁邊的 data 資料夾，不再寫入 %LOCALAPPDATA%。
ROOT = portable_base() / 'data'
VAULT = ROOT / 'vault.roenc'
AUTO_BACKUPS = ROOT / 'auto_backups'

def ensure_data_dir():
    """確認 data 資料夾存在而且可以寫入；不能寫入時丟出 OSError。"""
    ROOT.mkdir(parents=True, exist_ok=True)
    probe = ROOT / '.write_test'
    probe.write_text('ok', encoding='utf-8')
    probe.unlink()

def import_legacy_vault():
    """把舊版資料檔「複製」到可攜資料夾（不刪除原檔）；成功回傳 True，沒有舊檔或已有可攜資料時回傳 False。"""
    src = legacy_vault_path()
    if VAULT.exists() or not src.exists():
        return False
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = VAULT.with_suffix('.import.tmp')
    shutil.copy2(src, tmp)
    os.replace(tmp, VAULT)
    return True
DEFAULT = {'accounts':[], 'characters':[], 'routes':[], 'notes':[], 'airline_account':'', 'tables':[]}

def derive(password, salt):
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600000)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(password.encode('utf-8'))))

class Vault:
    def __init__(self):
        self.salt = None; self.fernet = None; self.data = None
    def open(self, password):
        if VAULT.exists():
            blob = json.loads(VAULT.read_text(encoding='utf-8'))
            salt = base64.b64decode(blob['salt']); f = derive(password, salt)
            try: data = json.loads(f.decrypt(blob['ciphertext'].encode()).decode('utf-8'))
            except (InvalidToken, ValueError): return False
            self.salt, self.fernet, self.data = salt, f, data
            for key,val in DEFAULT.items(): self.data.setdefault(key,copy.deepcopy(val))
            for collection in ('notes','tables'):
                for item in self.data[collection]:
                    if item.get('category','一般')=='一般':item['category']='未分類'
            for key in ('note_categories','table_categories','library_categories'):
                if key in self.data:self.data[key]=['未分類' if x=='一般' else x for x in self.data[key] if x!='一般' or '未分類' not in self.data[key]]
        else:
            self.salt=secrets.token_bytes(16); self.fernet=derive(password,self.salt)
            self.data=copy.deepcopy(DEFAULT); self.save()
        return True
    def save(self):
        ROOT.mkdir(parents=True,exist_ok=True)
        payload={'version':1,'salt':base64.b64encode(self.salt).decode(),
                 'ciphertext':self.fernet.encrypt(json.dumps(self.data,ensure_ascii=False).encode()).decode()}
        tmp=VAULT.with_suffix('.tmp')
        with open(tmp,'w',encoding='utf-8') as fp:
            json.dump(payload,fp);fp.flush();os.fsync(fp.fileno())
        os.replace(tmp,VAULT)
        try:self.snapshot()
        except OSError:pass
    def snapshot(self):
        # One encrypted snapshot per calendar day, keeping 14 recent days.
        AUTO_BACKUPS.mkdir(parents=True,exist_ok=True)
        dest=AUTO_BACKUPS / ('RO_'+datetime.now().strftime('%Y%m%d')+'.roenc')
        if not dest.exists():
            shutil.copy2(VAULT,dest)
        old=sorted(AUTO_BACKUPS.glob('RO_????????.roenc'))
        for path in old[:-14]:
            path.unlink()

def dialog(parent,title,fields,initial=None,secret_fields=()):
    win=tk.Toplevel(parent);win.title(title);win.transient(parent);win.grab_set();win.resizable(False,False)
    entries={}; initial=initial or {}
    for i,(key,label) in enumerate(fields):
        ttk.Label(win,text=label).grid(row=i,column=0,sticky='w',padx=12,pady=7)
        ent=ttk.Entry(win,width=42,show='●' if key in secret_fields else '')
        ent.insert(0,str(initial.get(key,'')));ent.grid(row=i,column=1,padx=12,pady=7)
        entries[key]=ent
    result=[]
    def submit():
        result.append({k:e.get().strip() for k,e in entries.items()});win.destroy()
    ttk.Button(win,text='取消',command=win.destroy).grid(row=len(fields),column=0,pady=12)
    ttk.Button(win,text='儲存',command=submit).grid(row=len(fields),column=1,pady=12)
    win.bind('<Return>',lambda e:submit());win.bind('<Escape>',lambda e:win.destroy())
    next(iter(entries.values())).focus_set();parent.wait_window(win)
    return result[0] if result else None

# 職業階段與名稱可獨立維護，並保留舊資料的原始 job 字串。
JOB_GROUPS = {
    '初心者': ['初心者', '超級初心者', '進階初心者', '超級初學者'],
    '一轉': ['劍士','魔法師','弓箭手','服事','商人','盜賊'],
    '二轉': ['騎士','十字軍','巫師','賢者','獵人','吟遊詩人','舞孃','祭司','武道家','鐵匠','鍊金術師','刺客','流氓'],
    '進階二轉': ['騎士領主','聖殿十字軍','超魔導師','智者','神射手','搞笑藝人','冷豔舞姬','神官','武術宗師','神工匠','創造者','十字刺客','神行太保'],
    '三轉': ['盧恩騎士','皇家禁衛隊','咒術士','妖術師','遊俠','宮廷樂師','浪姬舞者','大主教','修羅','機械工匠','基因學者','十字斬首者','魅影追蹤者'],
    '四轉': ['龍騎士','帝國聖衛軍','禁咒魔導士','元素支配者','風鷹狩獵者','天籟頌者','樂之舞靈','樞機主教','聖裁者','機甲神匠','生命締造者','深淵追跡者','暗影十字'],
    '擴充': ['跆拳少年','跆拳少女','拳聖','悟靈士','神槍手','忍者','反叛者','影狼','朧','召喚師','喵族'],
    '擴充進階': ['星帝','獵靈士','夜行使者','日影忍者','月影忍者','流浪忍者','疾風忍者','天帝','契靈士','魂靈師','德魯伊','卡諾斯','阿利提亞'],
    '自訂': []
}

# 只針對確定依性別區分名稱的職業過濾；其餘職業男女均可選。
GENDER_JOBS = {
    '男性': {'跆拳少女','舞孃','冷豔舞姬','浪姬舞者','樂之舞靈','朧'},
    '女性': {'跆拳少年','吟遊詩人','搞笑藝人','宮廷樂師','天籟頌者','影狼'},
}
def jobs_for(group, gender):
    jobs = JOB_GROUPS.get(group, [])
    return [j for j in jobs if j not in GENDER_JOBS.get(gender, set())]

def infer_job_group(job, saved_group=''):
    if saved_group in JOB_GROUPS: return saved_group
    for group, jobs in JOB_GROUPS.items():
        if job in jobs:return group
    return '自訂'

class App:
    def __init__(self,root):
        self.root=root;root.title(APP+' '+VERSION);root.geometry('1260x820');root.minsize(1000,650);root.configure(bg='#f8f1f1')
        self.vault=Vault();self.unlock()
        if self.vault.data is None:root.destroy();return
        self.build()
    @property
    def data(self):return self.vault.data
    def unlock(self):
        # 可攜版第一次啟動：這台電腦若有舊版資料，詢問是否複製一份過來（原檔保留）。
        if not VAULT.exists() and legacy_vault_path().exists():
            if messagebox.askyesno('找到舊版資料','這台電腦有舊版（安裝版）的資料：\n'+str(legacy_vault_path())+'\n\n要複製一份到可攜版資料夾嗎？\n（原本的檔案不會被刪除；主密碼不變）\n\n選「否」會建立全新的空白資料庫。',parent=self.root):
                try:import_legacy_vault()
                except OSError as e:messagebox.showerror('複製失敗',str(e),parent=self.root);return
        if not VAULT.exists():
            messagebox.showinfo('首次使用','請建立主密碼（至少 6 個字元）。\n遺失主密碼將無法復原加密資料。',parent=self.root)
            while True:
                a=simpledialog.askstring('建立主密碼','設定主密碼：',show='●',parent=self.root)
                if a is None:return
                if len(a)<6:messagebox.showerror('密碼太短','請至少輸入 6 個字元。');continue
                b=simpledialog.askstring('確認主密碼','再次輸入：',show='●',parent=self.root)
                if a!=b:messagebox.showerror('不一致','兩次輸入不同。');continue
                self.vault.open(a);break
        else:
            for _ in range(5):
                p=simpledialog.askstring('解鎖資料庫','請輸入主密碼：',show='●',parent=self.root)
                if p is None:return
                try:
                    if self.vault.open(p):break
                except (ValueError,KeyError,json.JSONDecodeError):
                    messagebox.showerror('檔案錯誤','加密資料庫格式有誤。');return
                messagebox.showerror('解鎖失敗','主密碼錯誤。')
    def save(self):
        try:self.vault.save()
        except Exception as exc:messagebox.showerror('儲存失敗',str(exc),parent=self.root)
    def copy(self,text):
        self.root.clipboard_clear();self.root.clipboard_append(text);self.root.update()
        self.status.set('已複製到剪貼簿（請留意其他程式可能讀取剪貼簿）')
    def build(self):
        # 乾燥玫瑰 × 奶油鉑金：Tk 的 ttk 控制項使用仿透光的淺色層次。
        rose='#e7c5cc'; paper='#fffaf5'; ink='#65535b'; platinum='#c8b7a5'
        style=ttk.Style(self.root);style.theme_use('clam')
        style.configure('.',font=('Microsoft JhengHei UI',11),background=paper,foreground=ink)
        style.configure('TFrame',background=paper)
        style.configure('TLabel',background=paper,foreground=ink)
        style.configure('TButton',padding=(14,10),background='#f7e9e9',foreground='#6b4e5b',borderwidth=1,relief='flat',bordercolor='#d7c0b9',lightcolor='#fffdf9',darkcolor='#d7c0b9')
        style.map('TButton',background=[('active','#f0d9df'),('pressed','#e7c4ce')])
        style.configure('Accent.TButton',background='#e9c9d0',foreground='#65424f',font=('Microsoft JhengHei UI',11,'bold'),bordercolor='#cbb7a5')
        style.map('Accent.TButton',background=[('active','#f0d4db')])
        style.configure('TNotebook',background='#f5e9e9',borderwidth=0,tabmargins=(10,7,0,0))
        style.configure('TNotebook.Tab',padding=(19,15),background='#efe0e1',foreground='#765d65',font=('Microsoft JhengHei UI',11,'bold'))
        style.map('TNotebook.Tab',background=[('selected',paper),('active','#f8edef')],foreground=[('selected','#9d6478')])
        style.configure('Treeview',background='#fffdfb',fieldbackground='#fffdfb',foreground=ink,rowheight=41,borderwidth=0,font=('Microsoft JhengHei UI',11))
        style.configure('Treeview.Heading',background='#f0e1e1',foreground='#765d65',padding=(11,13),font=('Microsoft JhengHei UI',11,'bold'),relief='flat')
        style.map('Treeview',background=[('selected','#eed0d8')],foreground=[('selected','#593b48')])
        style.configure('TEntry',padding=7,fieldbackground='#fffdfa')
        style.configure('TCombobox',padding=6,fieldbackground='#fffdfa')
        style.configure('TScrollbar',background='#edd9dc',troughcolor='#fff8f6')
        style.configure('Status.TLabel',background='#efe1e2',foreground='#765d65',padding=(16,10))
        header=tk.Frame(self.root,bg='#f1dfe1',height=105,highlightbackground='#c8b7a5',highlightthickness=2)
        header.pack(fill='x');header.pack_propagate(False)
        title=tk.Frame(header,bg='#f1dfe1');title.pack(side='left',padx=22,pady=13)
        tk.Label(title,text='✦  RO 冒險筆記',font=('Microsoft JhengHei UI',22,'bold'),bg='#f1dfe1',fg='#885d70').pack(anchor='w')
        tk.Label(title,text='RO 冒險資料管理  ·  '+VERSION,font=('Segoe UI',9),bg='#f1dfe1',fg='#967b81').pack(anchor='w',pady=(2,0))
        actions=ttk.Frame(header);actions.pack(side='right',padx=18,pady=24)
        ttk.Button(actions,text='變更主密碼',command=self.change_master_password).pack(side='right',padx=4)
        ttk.Button(actions,text='備份資料',command=self.backup).pack(side='right',padx=4)
        ttk.Button(actions,text='還原備份',command=self.restore).pack(side='right',padx=4)
        self.nb=ttk.Notebook(self.root);self.nb.pack(fill='both',expand=True,padx=16,pady=(14,8))
        self.pages={}
        for name in ('冒險總覽','全域搜尋','帳號管理','角色資料','遊戲筆記','貓貓航空﹉∥'):
            frame=ttk.Frame(self.nb,padding=23);self.nb.add(frame,text={'冒險總覽':'✧ 冒險總覽','全域搜尋':'⌕ 全域搜尋','帳號管理':'✦ 帳號管理','角色資料':'♜ 角色資料','遊戲筆記':'✎ 遊戲筆記','貓貓航空﹉∥':'✈ 貓貓航空﹉∥'}[name]);self.pages[name]=frame
        self.status=tk.StringVar(value='✦ 本機加密資料庫   ·   主密碼保護已啟用   ·   不連線、不自動登入遊戲')
        ttk.Label(self.root,textvariable=self.status,style='Status.TLabel',anchor='w').pack(fill='x')
        self.account_page();self.character_page();self.notes_page();self.airline_page();self.dashboard_page();self.search_page();self.nb.bind('<<NotebookTabChanged>>',self.tab_changed)
    def tree(self,parent,cols,widths=None):
        frame=ttk.Frame(parent);frame.pack(fill='both',expand=True,pady=8)
        tree=ttk.Treeview(frame,columns=cols,show='headings',selectmode='browse')
        for i,c in enumerate(cols):tree.heading(c,text=c);tree.column(c,width=(widths[i] if widths else 150),minwidth=70)
        scroll=ttk.Scrollbar(frame,orient='vertical',command=tree.yview);tree.configure(yscrollcommand=scroll.set)
        tree.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        return tree
    def selected(self,tree):
        sel=tree.selection();return int(sel[0]) if sel else None
    def refresh_all(self):
        self.refresh_accounts();self.refresh_characters();self.refresh_notes();self.refresh_airline();self.refresh_dashboard();self.refresh_search()
    def account_page(self):
        p=self.pages['帳號管理'];ttk.Label(p,text='✦  冒險者帳號簿',font=('Microsoft JhengHei UI',17,'bold')).pack(anchor='w',pady=(0,8))
        ttk.Label(p,text='一組帳密可連結多隻角色；選取帳號可查看旗下角色。清單不顯示密碼。').pack(anchor='w',pady=(0,10))
        bar=ttk.Frame(p);bar.pack(fill='x',pady=8)
        for label,action in [('新增帳號',self.add_account),('修改',self.edit_account),('刪除',self.delete_account),('複製帳號',lambda:self.copy_account(False)),('複製密碼',lambda:self.copy_account(True))]:
            ttk.Button(bar,text=label,command=action,style='Accent.TButton' if label.startswith('新增') else 'TButton').pack(side='left',padx=4)
        self.accounts_tree=self.tree(p,['暱稱','登入帳號','角色數','備註'],[170,240,100,350]);self.accounts_tree.bind('<<TreeviewSelect>>',self.show_account_characters);self.accounts_tree.bind('<Double-1>',lambda e:self.edit_account())
        ttk.Label(p,text='所選帳號的角色',font=('Microsoft JhengHei UI',13,'bold')).pack(anchor='w',pady=(12,4))
        self.account_characters=ttk.Treeview(p,columns=('角色','職業','等級'),show='headings',height=5)
        for col in ('角色','職業','等級'):self.account_characters.heading(col,text=col);self.account_characters.column(col,width=180,anchor='w')
        self.account_characters.pack(fill='x',pady=(0,8));self.refresh_accounts()
    def refresh_accounts(self):
        t=self.accounts_tree;t.delete(*t.get_children())
        for i,a in enumerate(self.data['accounts']):t.insert('', 'end',iid=str(i),values=(a['name'],a['login'],sum(c.get('account')==a['name'] for c in self.data['characters']),a.get('memo','')))
        self.show_account_characters()
    def show_account_characters(self,event=None):
        if not hasattr(self,'account_characters'):return
        t=self.account_characters;t.delete(*t.get_children())
        i=self.selected(self.accounts_tree)
        if i is None or i>=len(self.data['accounts']):return
        name=self.data['accounts'][i]['name']
        for c in self.data['characters']:
            if c.get('account')==name:t.insert('','end',values=(c.get('name',''),c.get('job',''),str(c.get('base','—'))+' / '+str(c.get('joblv','—'))))
    def add_account(self):
        d=dialog(self.root,'新增帳號',[('name','帳號暱稱'),('login','登入帳號'),('password','登入密碼'),('memo','備註')],secret_fields=('password',))
        if d:
            if not d['name'] or not d['login']:return messagebox.showwarning('資料不足','請輸入暱稱與登入帳號。')
            if any(a['name']==d['name'] for a in self.data['accounts']):return messagebox.showwarning('重複','帳號暱稱不能重複。')
            self.data['accounts'].append(d);self.save();self.refresh_all()
    def edit_account(self):
        i=self.selected(self.accounts_tree)
        if i is None:return
        old=self.data['accounts'][i]
        d=dialog(self.root,'修改帳號',[('name','帳號暱稱'),('login','登入帳號'),('password','登入密碼'),('memo','備註')],old,('password',))
        if d:
            if not d['name'] or not d['login']:return messagebox.showwarning('資料不足','暱稱與登入帳號不可空白。')
            if any(j!=i and a['name']==d['name'] for j,a in enumerate(self.data['accounts'])):return messagebox.showwarning('重複','帳號暱稱不能重複。')
            for ch in self.data['characters']:
                if ch.get('account')==old['name']:ch['account']=d['name']
            if self.data['airline_account']==old['name']:self.data['airline_account']=d['name']
            self.data['accounts'][i]=d;self.save();self.refresh_all()
    def delete_account(self):
        i=self.selected(self.accounts_tree)
        if i is None:return
        a=self.data['accounts'][i]
        if not messagebox.askyesno('刪除確認',f"刪除帳號「{a['name']}」？\n關聯角色資料不會被刪除，但帳號連結會清除。") :return
        for c in self.data['characters']:
            if c.get('account')==a['name']:c['account']=''
        if self.data['airline_account']==a['name']:self.data['airline_account']=''
        del self.data['accounts'][i];self.save();self.refresh_all()
    def copy_account(self,secret):
        i=self.selected(self.accounts_tree)
        if i is None:return messagebox.showinfo('提示','請先選擇帳號。')
        self.copy(self.data['accounts'][i]['password' if secret else 'login'])
    def character_page(self):
        p=self.pages['角色資料'];ttk.Label(p,text='♜  角色名冊   /   職業、等級與帳號對應',font=('Microsoft JhengHei UI',13,'bold')).pack(anchor='w')
        bar=ttk.Frame(p);bar.pack(fill='x',pady=8)
        for label,action in [('新增角色',self.add_character),('修改角色',self.edit_character),('刪除角色',self.delete_character)]:ttk.Button(bar,text=label,command=action,style='Accent.TButton' if label.startswith('新增') else 'TButton').pack(side='left',padx=4)
        self.chars_tree=self.tree(p,['角色名稱','職業','Base 等級','Job 等級','伺服器','所屬帳號','備註'],[180,120,90,90,100,140,250]);self.refresh_characters()
    def refresh_characters(self):
        t=self.chars_tree;t.delete(*t.get_children())
        for i,c in enumerate(self.data['characters']):t.insert('','end',iid=str(i),values=tuple(c.get(k,'') for k in ('name','job','base','joblv','server','account','memo')))
    def char_form(self,old=None):
        old=old or {'server':'查爾斯'}
        win=tk.Toplevel(self.root);win.title('角色資料｜職業選擇');win.transient(self.root)
        win.grab_set();win.resizable(False,False)
        win.columnconfigure(1,weight=1)
        entries={}
        def field(row,key,label,default=''):
            ttk.Label(win,text=label).grid(row=row,column=0,sticky='w',padx=14,pady=7)
            ent=ttk.Entry(win,width=43)
            ent.insert(0,str(old.get(key,default)))
            ent.grid(row=row,column=1,sticky='ew',padx=14,pady=7)
            entries[key]=ent
        field(0,'name','角色名稱')
        ttk.Label(win,text='角色性別').grid(row=1,column=0,sticky='w',padx=14,pady=7)
        gender_var=tk.StringVar(value=old.get('gender','未指定'))
        gender_cb=ttk.Combobox(win,textvariable=gender_var,values=['未指定','男性','女性'],state='readonly',width=40)
        gender_cb.grid(row=1,column=1,sticky='ew',padx=14,pady=7)
        ttk.Label(win,text='職業階段').grid(row=2,column=0,sticky='w',padx=14,pady=7)
        group_var=tk.StringVar(value=infer_job_group(old.get('job',''),old.get('job_group','')))
        group_cb=ttk.Combobox(win,textvariable=group_var,values=list(JOB_GROUPS),state='readonly',width=40)
        group_cb.grid(row=2,column=1,sticky='ew',padx=14,pady=7)
        ttk.Label(win,text='職業名稱').grid(row=3,column=0,sticky='w',padx=14,pady=7)
        job_var=tk.StringVar(value=old.get('job',''))
        job_cb=ttk.Combobox(win,textvariable=job_var,width=40)
        job_cb.grid(row=3,column=1,sticky='ew',padx=14,pady=7)
        ttk.Label(win,text='自訂職業可直接輸入；選擇其他階段會更新清單。',foreground='#667e92').grid(row=4,column=0,columnspan=2,sticky='w',padx=14)
        def update_jobs(*_):
            jobs=jobs_for(group_var.get(),gender_var.get())
            job_cb.configure(values=jobs,state='normal' if group_var.get()=='自訂' else 'readonly')
            if job_var.get() not in jobs:
                job_var.set('' if group_var.get()=='自訂' else (jobs[0] if jobs else ''))
        group_cb.bind('<<ComboboxSelected>>',update_jobs)
        gender_cb.bind('<<ComboboxSelected>>',update_jobs)
        job_cb.configure(values=jobs_for(group_var.get(),gender_var.get()),state='normal' if group_var.get()=='自訂' else 'readonly')
        field(5,'base','Base 等級')
        field(6,'joblv','Job 等級')
        field(7,'server','伺服器','查爾斯')
        ttk.Label(win,text='所屬帳號').grid(row=8,column=0,sticky='w',padx=14,pady=7)
        account_values=['（未指定）']+[a['name'] for a in self.data['accounts']]
        account_var=tk.StringVar(value=old.get('account','') or '（未指定）')
        account_cb=ttk.Combobox(win,textvariable=account_var,values=account_values,state='readonly',width=40)
        account_cb.grid(row=8,column=1,sticky='ew',padx=14,pady=7)
        field(9,'memo','備註')
        result=[]
        def submit():
            d={k:e.get().strip() for k,e in entries.items()}
            d['gender']=gender_var.get();d['job_group']=group_var.get();d['job']=job_var.get().strip();d['account']='' if account_var.get()=='（未指定）' else account_var.get()
            if not d['job']:
                messagebox.showwarning('缺少職業','請選擇或輸入職業名稱。',parent=win);return
            if d['account'] and d['account'] not in [a['name'] for a in self.data['accounts']]:
                messagebox.showwarning('帳號不存在','請先在帳號管理新增此帳號，或將所屬帳號留空。',parent=win);return
            result.append(d);win.destroy()
        ttk.Button(win,text='取消',command=win.destroy).grid(row=10,column=0,padx=14,pady=15)
        ttk.Button(win,text='儲存',command=submit,style='Accent.TButton').grid(row=10,column=1,padx=14,pady=15,sticky='e')
        win.bind('<Escape>',lambda _:win.destroy())
        entries['name'].focus_set();self.root.wait_window(win)
        return result[0] if result else None
    def add_character(self):
        d=self.char_form()
        if d and d['name']:self.data['characters'].append(d);self.save();self.refresh_all()
    def edit_character(self):
        i=self.selected(self.chars_tree)
        if i is None:return
        d=self.char_form(self.data['characters'][i])
        if d and d['name']:
            old=self.data['characters'][i]['name'];self.data['characters'][i]=d
            for r in self.data['routes']:
                if r['pilot']==old:r['pilot']=d['name']
            self.save();self.refresh_all()
    def delete_character(self):
        i=self.selected(self.chars_tree)
        if i is None:return
        c=self.data['characters'][i]
        if messagebox.askyesno('刪除確認',f"刪除「{c['name']}」？其航空航點紀錄會保留但失去角色關聯。"):
            del self.data['characters'][i];self.save();self.refresh_all()
    # 筆記和表格各自管理分類；保留舊版分類名稱作為筆記分類。
    def library_categories(self, kind=None):
        if kind is None:
            return ['全部'] + sorted(set(self.library_categories('notes')[1:] + self.library_categories('tables')[1:]))
        cats={'未分類'}
        for item in self.data[kind]:
            cats.add(item.get('category','未分類') or '未分類')
        key='note_categories' if kind=='notes' else 'table_categories'
        cats.update(self.data.setdefault(key,[]))
        if kind=='notes':cats.update(self.data.get('library_categories',[]))
        return ['全部']+sorted(cats)
    def notes_page(self):
        p=self.pages['遊戲筆記']
        ttk.Label(p,text='✧  冒險圖書館  /  圖文筆記與自訂表格',font=('Microsoft JhengHei UI',16,'bold')).pack(anchor='w',pady=(0,12))
        toolbar=ttk.Frame(p);toolbar.pack(fill='x',pady=(0,10))
        for label,cmd in [('新增筆記',self.add_note),('編輯筆記',self.edit_note),('新增表格',self.add_table),('修改表格',self.edit_table),('刪除選取',self.delete_library_item),('管理分類',self.manage_categories)]:
            ttk.Button(toolbar,text=label,command=cmd,style='Accent.TButton' if label.startswith('新增') else 'TButton').pack(side='left',padx=3)
        findbar=ttk.Frame(p);findbar.pack(fill='x',pady=(0,8))
        ttk.Label(findbar,text='搜尋標題、分類、內文：').pack(side='left')
        self.library_query=tk.StringVar();self.library_query.trace_add('write',lambda *_:self.refresh_notes())
        ttk.Entry(findbar,textvariable=self.library_query,width=48).pack(side='left',padx=8)
        ttk.Label(findbar,text='雙擊開啟筆記或表格',foreground='#9b7782').pack(side='left',padx=8)
        content=ttk.Frame(p);content.pack(fill='both',expand=True)
        sidebar=ttk.Frame(content,width=190);sidebar.pack(side='left',fill='y',padx=(0,12));sidebar.pack_propagate(False)
        ttk.Label(sidebar,text='分類篩選',font=('Microsoft JhengHei UI',12,'bold')).pack(anchor='w',pady=(0,7))
        self.library_scope=tk.StringVar(value='全部資料')
        scope=ttk.Combobox(sidebar,textvariable=self.library_scope,values=['全部資料','筆記','表格'],state='readonly',width=17)
        scope.pack(fill='x',pady=(0,8))
        scope.bind('<<ComboboxSelected>>',lambda e:self.refresh_notes())
        self.category_list=tk.Listbox(sidebar,font=('Microsoft JhengHei UI',11),bg='#fff9f6',fg='#765661',selectbackground='#e8cbd2',relief='flat',highlightthickness=1,highlightbackground='#d8c3ba',exportselection=False)
        self.category_list.pack(fill='both',expand=True)
        self.category_list.bind('<<ListboxSelect>>',lambda e:self.refresh_notes())
        main=ttk.Frame(content);main.pack(side='left',fill='both',expand=True)
        self.library_tree=self.tree(main,['類型','分類','名稱','內容摘要／欄位'],[90,145,220,510])
        self.library_tree.bind('<Double-1>',lambda e:self.open_library_item() if self.library_tree.identify_row(e.y) else None)
        self.refresh_notes()
    def refresh_notes(self):
        if not hasattr(self,'library_tree'):return
        current=self.category_list.get(self.category_list.curselection()[0]) if self.category_list.curselection() else '全部'
        scope=self.library_scope.get()
        kind={'筆記':'notes','表格':'tables'}.get(scope)
        categories=self.library_categories(kind)
        if kind is None:current='全部'  # 全部資料模式不限制分類，以便跨類型搜尋
        self.category_list.delete(0,'end')
        for c in categories:self.category_list.insert('end',c)
        self.category_list.selection_set(categories.index(current) if current in categories else 0)
        query=self.library_query.get().casefold().strip()
        tree=self.library_tree;tree.delete(*tree.get_children());self.library_index={}
        for kind,key in [('筆記','notes'),('表格','tables')]:
            if scope!='全部資料' and kind!=scope:continue
            for i,item in enumerate(self.data[key]):
                cat=item.get('category','未分類') or '未分類'
                if current!='全部' and cat!=current:continue
                body=item.get('body','') if key=='notes' else '、'.join(item.get('columns',[]))
                if key=='notes' and item.get('blocks'):
                    body=' '.join(b.get('text','') for b in item['blocks'] if b.get('type')=='text')
                name=item.get('title','') if key=='notes' else item.get('name','')
                if query not in (cat+' '+name+' '+body).casefold():continue
                iid=f'{key}:{i}';self.library_index[iid]=(key,i)
                tree.insert('','end',iid=iid,values=(kind,cat,name,body.replace('\n',' ')[:110]))
    def library_selected(self):
        ids=self.library_tree.selection()
        return self.library_index.get(ids[0]) if ids else None
    def open_library_item(self):
        selected=self.library_selected()
        if not selected:return
        if selected[0]=='notes':self.read_note()
        else:self.open_table()
    def manage_categories(self):
        w=tk.Toplevel(self.root);w.title('管理分類');w.geometry('470x470');w.transient(self.root)
        ttk.Label(w,text='筆記分類與表格分類分開管理',padding=12).pack(anchor='w')
        kindvar=tk.StringVar(value='筆記')
        kindbox=ttk.Combobox(w,textvariable=kindvar,values=['筆記','表格'],state='readonly')
        kindbox.pack(fill='x',padx=12,pady=6)
        lb=tk.Listbox(w,font=('Microsoft JhengHei UI',11));lb.pack(fill='both',expand=True,padx=12,pady=6)
        def kind():return 'notes' if kindvar.get()=='筆記' else 'tables'
        def key():return 'note_categories' if kind()=='notes' else 'table_categories'
        def reload(*_):
            lb.delete(0,'end')
            for c in self.library_categories(kind())[1:]:lb.insert('end',c)
        kindbox.bind('<<ComboboxSelected>>',reload)
        def chosen():return lb.get(lb.curselection()[0]) if lb.curselection() else None
        def add():
            val=simpledialog.askstring('新增分類','分類名稱：',parent=w)
            if val and val.strip():
                val=val.strip()
                if val not in self.data.setdefault(key(),[]):self.data[key()].append(val)
                self.save();reload();self.refresh_notes()
        def rename():
            old=chosen()
            if not old or old=='未分類':return
            val=simpledialog.askstring('重新命名','新分類名稱：',initialvalue=old,parent=w)
            if not val or not val.strip():return
            val=val.strip()
            for item in self.data[kind()]:
                if item.get('category','未分類')==old:item['category']=val
            cs=self.data.setdefault(key(),[])
            if old in cs:cs.remove(old)
            if val not in cs:cs.append(val)
            # 舊版共用分類只作為筆記分類保留，改名時同步遷移。
            if kind()=='notes':
                legacy=self.data.setdefault('library_categories',[])
                if old in legacy:legacy.remove(old)
            self.save();reload();self.refresh_notes()
        def delete():
            old=chosen()
            if not old or old=='未分類':return
            if not messagebox.askyesno('刪除分類',f'刪除「{old}」分類？\n所屬資料會保留，移到「未分類」。',parent=w):return
            for item in self.data[kind()]:
                if item.get('category','未分類')==old:item['category']='未分類'
            cs=self.data.setdefault(key(),[])
            if old in cs:cs.remove(old)
            if kind()=='notes':
                legacy=self.data.setdefault('library_categories',[])
                if old in legacy:legacy.remove(old)
            self.save();reload();self.refresh_notes()
        bar=ttk.Frame(w);bar.pack(pady=10)
        for label,cmd in [('新增',add),('重新命名',rename),('刪除',delete)]:ttk.Button(bar,text=label,command=cmd).pack(side='left',padx=4)
        reload()
    def make_rich_window(self,old=None,readonly=False):
        old=old or {};w=tk.Toplevel(self.root);w.title(('閱讀' if readonly else '編輯')+'筆記 · '+old.get('title','新筆記'));w.geometry('920x720');w.minsize(700,520);w.transient(self.root)
        head=ttk.Frame(w,padding=12);head.pack(fill='x')
        ttk.Label(head,text='分類').grid(row=0,column=0,padx=5)
        category=ttk.Combobox(head,values=self.library_categories('notes')[1:],width=17)
        category.set(old.get('category','未分類'));category.grid(row=0,column=1,padx=5)
        ttk.Label(head,text='標題').grid(row=0,column=2,padx=5)
        title=ttk.Entry(head,width=44);title.insert(0,old.get('title',''));title.grid(row=0,column=3,padx=5,sticky='ew');head.columnconfigure(3,weight=1)
        tools=ttk.Frame(w,padding=(12,2));tools.pack(fill='x')
        footer=ttk.Frame(w,padding=(12,10));footer.pack(side='bottom',fill='x')
        editor_frame=ttk.Frame(w,padding=(12,5));editor_frame.pack(fill='both',expand=True)
        body=tk.Text(editor_frame,wrap='word',undo=True,font=('Microsoft JhengHei UI',12),bg='#fffaf7',fg='#5d4d55',padx=16,pady=14,spacing1=3,spacing3=6)
        sc=ttk.Scrollbar(editor_frame,command=body.yview);body.configure(yscrollcommand=sc.set)
        body.pack(side='left',fill='both',expand=True);sc.pack(side='right',fill='y')
        body.tag_configure('bold',font=('Microsoft JhengHei UI',12,'bold'))
        body.tag_configure('heading',font=('Microsoft JhengHei UI',17,'bold'),foreground='#986777')
        body.tag_configure('rose',foreground='#b36e86')
        body._images={};body._image_counter=0
        def insert_image(im,raw=None):
            if im.width*im.height>22000000:
                messagebox.showwarning('圖片太大','圖片解析度過高，請先縮小。',parent=w);return
            im=im.convert('RGB');buf=io.BytesIO();im.save(buf,format='PNG',optimize=True)
            blob=raw or base64.b64encode(buf.getvalue()).decode('ascii')
            if len(blob)>5_500_000:
                messagebox.showwarning('圖片太大','單張圖片請控制在約 4 MB 以內。',parent=w);return
            preview=im.copy();preview.thumbnail((720,420),Image.Resampling.LANCZOS)
            photo=ImageTk.PhotoImage(preview,master=w)
            body._image_counter+=1;name=f'picture_{body._image_counter}'
            body._images[name]=(photo,blob)
            body.image_create('insert',image=photo,name=name,padx=6,pady=8)
            body.insert('insert','\n')
        def add_file():
            path=filedialog.askopenfilename(parent=w,filetypes=[('圖片','*.png *.jpg *.jpeg *.webp *.bmp'),('所有檔案','*.*')])
            if path:
                try:
                    with Image.open(path) as im:insert_image(im.copy())
                except Exception as exc:messagebox.showerror('圖片錯誤',str(exc),parent=w)
        def paste_image(event=None):
            try:
                clip=ImageGrab.grabclipboard()
                if isinstance(clip,Image.Image):insert_image(clip);return 'break'
                if isinstance(clip,list) and clip:
                    with Image.open(clip[0]) as im:insert_image(im.copy())
                    return 'break'
            except Exception:pass
            return None
        def format_selection(tag):
            try:a,b=body.index('sel.first'),body.index('sel.last')
            except tk.TclError:return
            if tag in body.tag_names(a):body.tag_remove(tag,a,b)
            else:body.tag_add(tag,a,b)
        if not readonly:
            for label,cmd in [('粗體',lambda:format_selection('bold')),('大標題',lambda:format_selection('heading')),('玫瑰色',lambda:format_selection('rose')),('插入圖片',add_file),('貼上截圖',paste_image)]:
                ttk.Button(tools,text=label,command=cmd).pack(side='left',padx=3)
            body.bind('<Control-v>',paste_image)
            body.bind('<Control-V>',paste_image)
        else:
            category.configure(state='disabled');title.configure(state='readonly')
        # 舊版純文字筆記直接顯示；新版逐段還原文字與圖片。
        blocks=old.get('blocks')
        if blocks is None:blocks=[{'type':'text','text':old.get('body',''),'tags':[]}]
        for block in blocks:
            if block.get('type')=='image':
                try:
                    blob=block['data'];im=Image.open(io.BytesIO(base64.b64decode(blob)));insert_image(im,blob)
                except Exception:body.insert('end','[圖片無法讀取]')
            elif block.get('type')=='text':
                start=body.index('end-1c');body.insert('end',block.get('text',''))
                for tag in block.get('tags',[]):
                    if tag in ('bold','heading','rose'):body.tag_add(tag,start,body.index('end-1c'))
        if readonly:body.configure(state='disabled')
        result=[]
        def save_note():
            if not title.get().strip():return messagebox.showwarning('請輸入標題','標題不可空白。',parent=w)
            parts=[]
            # dump 依畫面順序保存文字、圖片與文字標籤，避免丟失圖片順序。
            active=set()
            for typ,val,idx in body.dump('1.0','end-1c',text=True,image=True,tag=True):
                if typ=='tagon':active.add(val)
                elif typ=='tagoff':active.discard(val)
                elif typ=='text':
                    tags=sorted(active.intersection({'bold','heading','rose'}))
                    if parts and parts[-1]['type']=='text' and parts[-1]['tags']==tags:parts[-1]['text']+=val
                    else:parts.append({'type':'text','text':val,'tags':tags})
                elif typ=='image':
                    key=next((k for k in body._images if val==k or val.endswith('.'+k)),None)
                    if key:parts.append({'type':'image','data':body._images[key][1]})
            plaintext=''.join(b['text'] for b in parts if b['type']=='text')
            result.append({'category':category.get().strip() or '未分類','title':title.get().strip(),'body':plaintext,'blocks':parts})
            w.destroy()
        if readonly:
            ttk.Button(footer,text='關閉閱讀',command=w.destroy).pack(side='right',padx=5)
        else:
            ttk.Button(footer,text='確認儲存',command=save_note,style='Accent.TButton').pack(side='right',padx=5)
            ttk.Button(footer,text='取消',command=w.destroy).pack(side='right',padx=5)
            ttk.Label(footer,text='Ctrl+S 也可以儲存').pack(side='left',padx=5)
            w.bind('<Control-s>',lambda event:save_note())
            w.bind('<Control-S>',lambda event:save_note())
        if not readonly:w.grab_set();self.root.wait_window(w)
        return result[0] if result else None
    def note_form(self,old=None):return self.make_rich_window(old,False)
    def add_note(self):
        d=self.note_form()
        if d:self.data['notes'].append(d);self.save();self.refresh_notes();self.refresh_dashboard()
    def read_note(self):
        selected=self.library_selected()
        if selected and selected[0]=='notes':self.make_rich_window(self.data['notes'][selected[1]],True)
    def edit_note(self):
        selected=self.library_selected()
        if not selected or selected[0]!='notes':return
        i=selected[1];d=self.note_form(self.data['notes'][i])
        if d:self.data['notes'][i]=d;self.save();self.refresh_notes()
    def delete_note(self):
        selected=self.library_selected()
        if selected and selected[0]=='notes' and messagebox.askyesno('確認','確定刪除這篇筆記？'):
            del self.data['notes'][selected[1]];self.save();self.refresh_notes()
    def delete_library_item(self):
        selected=self.library_selected()
        if not selected:return
        if selected[0]=='notes':self.delete_note()
        else:self.delete_table()
    def add_table(self):
        d=dialog(self.root,'新增自訂表格',[('name','表格名稱'),('category','分類'),('columns','欄位名稱（用逗號分隔）')],{'category':'未分類','columns':'名稱,數量,備註'})
        if d and d['name']:
            cols=[c.strip() for c in d['columns'].replace('，',',').split(',') if c.strip()]
            if not cols:return messagebox.showwarning('提示','至少需要一個欄位。')
            self.data['tables'].append({'name':d['name'],'category':d['category'] or '未分類','columns':cols,'rows':[]});self.save()
            self.library_query.set('');self.category_list.selection_clear(0,'end');self.category_list.selection_set(0);self.refresh_notes()
            iid=f"tables:{len(self.data['tables'])-1}"
            if iid in self.library_index:self.library_tree.selection_set(iid);self.library_tree.focus(iid)
            self.open_table()
    def edit_table(self):
        selected=self.library_selected()
        if not selected or selected[0]!='tables':
            return messagebox.showinfo('提示','請先選取要修改的表格。',parent=self.root)
        table=self.data['tables'][selected[1]]
        old_columns=list(table.get('columns',[]))
        d=dialog(self.root,'修改表格設定',[
            ('name','表格名稱'),('category','分類'),('columns','欄位名稱（用逗號分隔）')],
            {'name':table.get('name',''),'category':table.get('category','未分類'),
             'columns':','.join(old_columns)})
        if not d:return
        cols=[x.strip() for x in d['columns'].replace('，',',').split(',') if x.strip()]
        if not d['name'].strip() or not cols:
            return messagebox.showwarning('資料不足','請輸入表格名稱與至少一個欄位。',parent=self.root)
        if len(cols)!=len(set(cols)):
            return messagebox.showwarning('重複欄位','欄位名稱不可重複。',parent=self.root)
        removed=[c for c in old_columns if c not in cols]
        if removed and not messagebox.askyesno('確認刪除欄位',
                '下列欄位將刪除，該欄原有資料也會消失：\n'+ '、'.join(removed)+'\n確定繼續？',parent=self.root):return
        old_positions={name:i for i,name in enumerate(old_columns)}
        table['rows']=[[row[old_positions[c]] if c in old_positions and old_positions[c]<len(row) else ''
                        for c in cols] for row in table.get('rows',[])]
        table.update(name=d['name'].strip(),category=d['category'].strip() or '未分類',columns=cols)
        self.save();self.refresh_notes();self.refresh_search()

    def delete_table(self):
        selected=self.library_selected()
        if selected and selected[0]=='tables' and messagebox.askyesno('確認','確定刪除整張表格與所有資料？'):
            del self.data['tables'][selected[1]];self.save();self.refresh_notes()
    def open_table(self):
        selected=self.library_selected()
        if not selected or selected[0]!='tables':return messagebox.showinfo('提示','請先選擇表格。')
        table=self.data['tables'][selected[1]]
        w=tk.Toplevel(self.root);w.title('表格：'+table['name']);w.geometry('1100x700');w.minsize(650,400)
        bar=ttk.Frame(w,padding=8);bar.pack(fill='x')
        ttk.Label(w,text='雙擊儲存格直接修改｜Enter 下一列｜Tab 下一欄｜Ctrl+C 複製｜Ctrl+V 貼上（可貼 Excel 多格）').pack(anchor='w',padx=12,pady=(0,5))
        t=self.tree(w,table['columns'])
        active=[None]
        def refresh():
            t.delete(*t.get_children())
            for j,row in enumerate(table['rows']):t.insert('','end',iid=str(j),values=row)
        def ensure_row(i):
            while len(table['rows'])<=i:table['rows'].append(['']*len(table['columns']))
        def save_cell(i,j,value):
            if i<0 or j<0 or j>=len(table['columns']):return
            ensure_row(i)
            row=table['rows'][i]
            while len(row)<len(table['columns']):row.append('')
            row[j]=value
            self.save()
            if t.exists(str(i)):t.item(str(i),values=row)
            else:refresh()
            self.refresh_notes()
        def close_editor(commit=True):
            info=active[0]
            if info is None:return None
            entry,i,j=info
            value=entry.get()
            active[0]=None
            entry.destroy()
            if commit:save_cell(i,j,value)
            return (i,j)
        def edit_cell(i,j):
            close_editor()
            if i<0 or j<0 or j>=len(table['columns']):return
            ensure_row(i)
            if not t.exists(str(i)):refresh()
            t.see(str(i));t.selection_set(str(i));t.focus(str(i))
            bbox=t.bbox(str(i),f'#{j+1}')
            if not bbox:return
            x,y,width,height=bbox
            entry=ttk.Entry(t)
            entry.insert(0,str(table['rows'][i][j]))
            entry.place(x=x,y=y,width=max(width,45),height=height)
            active[0]=(entry,i,j)
            entry.focus_set();entry.select_range(0,'end')
            def advance(di,dj):
                if active[0] is None:return 'break'
                close_editor()
                ni,nj=i+di,j+dj
                if nj>=len(table['columns']):ni+=1;nj=0
                if nj<0:ni=max(0,ni-1);nj=len(table['columns'])-1
                edit_cell(ni,nj)
                return 'break'
            entry.bind('<Return>',lambda e:advance(1,0))
            entry.bind('<Tab>',lambda e:advance(0,1))
            entry.bind('<Shift-Tab>',lambda e:advance(0,-1))
            entry.bind('<Escape>',lambda e:(close_editor(False),'break')[1])
            entry.bind('<FocusOut>',lambda e:close_editor())
        def clicked(event):
            rid=t.identify_row(event.y);cid=t.identify_column(event.x)
            if rid and cid:edit_cell(int(rid),int(cid[1:])-1)
        def selected_cell():
            info=active[0]
            if info:return info[1],info[2]
            sel=t.selection()
            return (int(sel[0]),0) if sel else (None,None)
        def copy_cells(event=None):
            i,j=selected_cell()
            if i is None:return 'break'
            if active[0]:return None
            w.clipboard_clear();w.clipboard_append(str(table['rows'][i][j]))
            return 'break'
        def paste_cells(event=None):
            if active[0]:return None
            i,j=selected_cell()
            if i is None:i,j=0,0
            try:clip=w.clipboard_get()
            except tk.TclError:return 'break'
            lines=clip.replace('\r\n','\n').replace('\r','\n').split('\n')
            if lines and lines[-1]=='':lines.pop()
            if not lines:return 'break'
            cells=[line.split('\t') for line in lines]
            if any(j+len(row)>len(table['columns']) for row in cells):
                messagebox.showwarning('貼上範圍超出欄位','貼上的資料超過目前表格欄位數，請先增加欄位。',parent=w)
                return 'break'
            for ri,row in enumerate(cells):
                ensure_row(i+ri)
                for cj,value in enumerate(row):table['rows'][i+ri][j+cj]=value
            self.save();refresh();self.refresh_notes()
            t.selection_set(str(i));t.focus(str(i))
            return 'break'
        def edit(new=False):
            close_editor()
            idx=None if new else self.selected(t)
            if not new and idx is None:return
            old=table['rows'][idx] if idx is not None else ['']*len(table['columns'])
            fields=[(str(k),col) for k,col in enumerate(table['columns'])]
            d=dialog(w,'新增資料' if new else '修改資料',fields,{str(k):old[k] if k<len(old) else '' for k in range(len(fields))})
            if d:
                vals=[d[str(k)] for k in range(len(fields))]
                if new:table['rows'].append(vals)
                else:table['rows'][idx]=vals
                self.save();refresh();self.refresh_notes()
        def remove():
            close_editor()
            idx=self.selected(t)
            if idx is not None and messagebox.askyesno('確認','刪除這筆資料？',parent=w):
                del table['rows'][idx];self.save();refresh();self.refresh_notes()
        def export_csv():
            close_editor()
            path=filedialog.asksaveasfilename(parent=w,defaultextension='.csv',filetypes=[('CSV','*.csv')])
            if path:
                with open(path,'w',encoding='utf-8-sig',newline='') as f:
                    wr=csv.writer(f);wr.writerow(table['columns']);wr.writerows(table['rows'])
        def move(event):
            if active[0]:return None
            i,j=selected_cell()
            if i is None:return None
            if event.keysym=='Down':i=min(i+1,len(table['rows'])-1)
            elif event.keysym=='Up':i=max(0,i-1)
            elif event.keysym=='Right':j=min(j+1,len(table['columns'])-1)
            elif event.keysym=='Left':j=max(0,j-1)
            if event.keysym in ('Right','Left'):
                edit_cell(i,j)
                return 'break'
            if t.exists(str(i)):t.selection_set(str(i));t.focus(str(i));t.see(str(i))
            return 'break'
        t.bind('<Double-1>',clicked)
        t.bind('<Control-c>',copy_cells)
        t.bind('<Control-v>',paste_cells)
        t.bind('<Return>',lambda e:(edit_cell(*(selected_cell() if selected_cell()[0] is not None else (0,0))),'break')[1])
        for key in ('<Up>','<Down>','<Left>','<Right>'):t.bind(key,move)
        for label,action in [('新增列',lambda:edit(True)),('刪除列',remove),('匯出 CSV',export_csv)]:
            ttk.Button(bar,text=label,command=action,style='Accent.TButton' if label.startswith('新增') else 'TButton').pack(side='left',padx=4)
        refresh()
    def airline_page(self):
        p=self.pages['貓貓航空﹉∥']
        ttk.Label(p,text='✈  貓貓航空﹉∥   /   傳送航線管理',font=('Microsoft JhengHei UI',15,'bold')).pack(anchor='w')
        head=ttk.Frame(p);head.pack(fill='x',pady=8)
        ttk.Label(head,text='固定航空帳號：').pack(side='left')
        self.air_account=tk.StringVar();self.air_combo=ttk.Combobox(head,textvariable=self.air_account,state='readonly',width=26)
        self.air_combo.pack(side='left',padx=4);self.air_combo.bind('<<ComboboxSelected>>',self.air_changed)
        ttk.Button(head,text='複製帳號',command=lambda:self.copy_air(False)).pack(side='left',padx=3)
        ttk.Button(head,text='複製密碼',command=lambda:self.copy_air(True)).pack(side='left',padx=3)
        line=ttk.Frame(p);line.pack(fill='x',pady=8)
        ttk.Label(line,text='搜尋角色、目的地或備註：').pack(side='left')
        self.air_search=tk.StringVar();self.air_search.trace_add('write',lambda *_:self.refresh_airline())
        ttk.Entry(line,textvariable=self.air_search,width=35).pack(side='left',padx=5)
        for label,action in [('新增航點',self.add_route),('修改航點',self.edit_route),('刪除航點',self.delete_route)]:
            ttk.Button(line,text=label,command=action).pack(side='left',padx=3)
        ttk.Label(p,text='一個角色可記錄多個目的地；雙擊航線即可編輯。').pack(anchor='w')
        self.air_tree=self.tree(p,['角色名稱','目的地','備註'],[220,300,450])
        self.air_tree.bind('<Double-1>',lambda e:self.edit_route())
        self.refresh_airline()
    def air_changed(self,*_):
        self.data['airline_account']=self.air_account.get();self.save();self.refresh_airline()
    def refresh_airline(self):
        names=[a['name'] for a in self.data['accounts']];self.air_combo['values']=names
        current=self.data.get('airline_account','')
        if current not in names:current=''
        self.air_account.set(current)
        t=self.air_tree;t.delete(*t.get_children())
        q=self.air_search.get().strip().casefold()
        for i,r in enumerate(self.data['routes']):
            visible=(r.get('pilot',''),r.get('destination',''),r.get('memo',''))
            if q in ' '.join(str(v) for v in visible).casefold():
                t.insert('','end',iid=str(i),values=visible)
    def copy_air(self,secret):
        name=self.data.get('airline_account','')
        account=next((a for a in self.data['accounts'] if a['name']==name),None)
        if not account:return messagebox.showinfo('提示','請先在帳號管理新增航空帳號，並在此選擇。')
        self.copy(account['password' if secret else 'login'])
    def route_form(self,old=None):
        old=old or {}
        win=tk.Toplevel(self.root);win.title('新增航點' if not old else '修改航點')
        win.transient(self.root);win.grab_set();win.resizable(False,False)
        win.columnconfigure(1,weight=1)
        names=sorted({str(c.get('name','')).strip() for c in self.data['characters'] if c.get('name')})
        previous=old.get('pilot','')
        if previous and previous not in names:names.append(previous)
        ttk.Label(win,text='角色名稱').grid(row=0,column=0,padx=16,pady=12,sticky='w')
        pilot=tk.StringVar(value=previous)
        cb=ttk.Combobox(win,textvariable=pilot,values=names,state='readonly',width=42)
        cb.grid(row=0,column=1,padx=16,pady=12,sticky='ew')
        ttk.Label(win,text='目的地').grid(row=1,column=0,padx=16,pady=12,sticky='w')
        destination=ttk.Entry(win,width=45);destination.insert(0,old.get('destination',''))
        destination.grid(row=1,column=1,padx=16,pady=12,sticky='ew')
        ttk.Label(win,text='備註').grid(row=2,column=0,padx=16,pady=12,sticky='nw')
        memo=tk.Text(win,width=45,height=5,wrap='word',font=('Microsoft JhengHei UI',11),bg='#fffdfa',fg='#765d65')
        memo.insert('1.0',old.get('memo',''));memo.grid(row=2,column=1,padx=16,pady=12,sticky='ew')
        result=[]
        def submit():
            name=pilot.get().strip();place=destination.get().strip()
            if not name or not place:
                messagebox.showwarning('資料不足','請選擇角色名稱並填寫目的地。',parent=win);return
            d=dict(old) # 保留舊版隱藏欄位，避免既有資料遺失
            d.update(pilot=name,destination=place,memo=memo.get('1.0','end-1c').strip())
            result.append(d);win.destroy()
        ttk.Button(win,text='取消',command=win.destroy).grid(row=3,column=0,padx=16,pady=16)
        ttk.Button(win,text='儲存',command=submit,style='Accent.TButton').grid(row=3,column=1,padx=16,pady=16,sticky='e')
        win.bind('<Escape>',lambda _:win.destroy())
        (destination if previous else cb).focus_set()
        self.root.wait_window(win)
        return result[0] if result else None
    def add_route(self):
        d=self.route_form()
        if d:self.data['routes'].append(d);self.save();self.refresh_airline()
    def edit_route(self):
        i=self.selected(self.air_tree)
        if i is None:return
        d=self.route_form(self.data['routes'][i])
        if d:self.data['routes'][i]=d;self.save();self.refresh_airline()
    def delete_route(self):
        i=self.selected(self.air_tree)
        if i is not None and messagebox.askyesno('確認','確定刪除此傳送點？'):
            del self.data['routes'][i];self.save();self.refresh_airline()
    def tab_changed(self,event=None):
        name=self.nb.tab(self.nb.select(),'text')
        if '總覽' in name:self.refresh_dashboard()
        if '搜尋' in name:self.refresh_search()
    def dashboard_page(self):
        p=self.pages['冒險總覽']
        ttk.Label(p,text='✧  冒險者大廳',font=('Microsoft JhengHei UI',18,'bold')).pack(anchor='w',pady=(0,4))
        ttk.Label(p,text='角色卡片、帳號概況與貓貓航空快速入口').pack(anchor='w')
        self.stats=ttk.Label(p,text='',font=('Microsoft JhengHei UI',12,'bold'))
        self.stats.pack(anchor='w',pady=(16,10))
        bar=ttk.Frame(p);bar.pack(fill='x',pady=5)
        ttk.Button(bar,text='＋ 新增角色',command=self.add_character,style='Accent.TButton').pack(side='left',padx=4)
        ttk.Button(bar,text='✈ 前往貓貓航空',command=lambda:self.nb.select(self.pages['貓貓航空﹉∥'])).pack(side='left',padx=4)
        ttk.Button(bar,text='⌕ 全域搜尋',command=lambda:self.nb.select(self.pages['全域搜尋'])).pack(side='left',padx=4)
        outer=ttk.Frame(p);outer.pack(fill='both',expand=True)
        self.cards_canvas=tk.Canvas(outer,bg='#fbf4f0',highlightthickness=0)
        sc=ttk.Scrollbar(outer,orient='vertical',command=self.cards_canvas.yview)
        self.cards_canvas.configure(yscrollcommand=sc.set)
        sc.pack(side='right',fill='y');self.cards_canvas.pack(side='left',fill='both',expand=True)
        self.cards_area=tk.Frame(self.cards_canvas,bg='#fbf4f0')
        self.cards_canvas.create_window((0,0),window=self.cards_area,anchor='nw',tags='content')
        self.cards_area.bind('<Configure>',lambda e:self.cards_canvas.configure(scrollregion=self.cards_canvas.bbox('all')))
        self.cards_canvas.bind('<Configure>',lambda e:self.cards_canvas.itemconfigure('content',width=e.width))
        self.refresh_dashboard()
    def refresh_dashboard(self):
        if not hasattr(self,'cards_area'):return
        for w in self.cards_area.winfo_children():w.destroy()
        chars=self.data['characters'];routes=self.data['routes']
        self.stats.configure(text=f"帳號 {len(self.data['accounts'])} 個     角色 {len(chars)} 隻     航點 {len(routes)} 個     筆記 {len(self.data['notes'])} 篇")
        if not chars:
            tk.Label(self.cards_area,text='目前沒有角色，點選「新增角色」建立第一張角色卡片。',bg='#fbf4f0',fg='#886d78',font=('Microsoft JhengHei UI',12)).pack(pady=50)
            return
        # 卡片只呈現角色名冊中的同一份資料，不建立第二份角色紀錄。
        for i,c in enumerate(chars):
            r,col=divmod(i,3)
            frame=tk.Frame(self.cards_area,bg='#fffaf5',highlightbackground='#c7b6a2',highlightthickness=2,width=325,height=218)
            frame.grid(row=r,column=col,padx=12,pady=12,sticky='nsew');frame.grid_propagate(False)
            tk.Frame(frame,bg='#c7b6a2',height=3).pack(fill='x')
            tk.Label(frame,text='✧  '+c.get('name','未命名'),font=('Microsoft JhengHei UI',16,'bold'),bg='#fffaf5',fg='#765661',anchor='w',wraplength=285).pack(fill='x',padx=17,pady=(15,9))
            tk.Label(frame,text='✦  '+c.get('job','—')+'  ·  '+c.get('server','查爾斯'),font=('Microsoft JhengHei UI',11),bg='#f4e7e7',fg='#765661',anchor='w').pack(fill='x',padx=15,ipady=5)
            tk.Label(frame,text='Base  '+str(c.get('base') or '—')+'      Job  '+str(c.get('joblv') or '—'),font=('Microsoft JhengHei UI',11),bg='#fffaf5',fg='#8b7076',anchor='w').pack(fill='x',padx=17,pady=(9,3))
            tk.Label(frame,text='所屬帳號  ·  '+(c.get('account') or '未指定'),font=('Microsoft JhengHei UI',11),bg='#fffaf5',fg='#8b7076',anchor='w').pack(fill='x',padx=17)
            ttk.Button(frame,text='查看／編輯角色  ›',command=lambda idx=i:self.open_character_card(idx)).pack(anchor='e',padx=14,pady=8)
        for col in range(3):self.cards_area.grid_columnconfigure(col,weight=1)
    def open_character_card(self,idx):
        self.nb.select(self.pages['角色資料']);self.chars_tree.selection_set(str(idx));self.chars_tree.see(str(idx));self.edit_character()
    def search_page(self):
        p=self.pages['全域搜尋']
        ttk.Label(p,text='⌕  冒險資料全域搜尋',font=('Microsoft JhengHei UI',17,'bold')).pack(anchor='w')
        ttk.Label(p,text='可搜尋角色、帳號暱稱、航線、筆記與自訂表格；為保護帳密，不會搜尋或顯示密碼。').pack(anchor='w',pady=(3,10))
        self.global_query=tk.StringVar();self.global_query.trace_add('write',lambda *_:self.refresh_search())
        ttk.Entry(p,textvariable=self.global_query,font=('Microsoft JhengHei UI',12)).pack(fill='x',pady=6)
        self.search_tree=self.tree(p,['類型','名稱／目的地','相關資訊'],[150,300,640]);self.search_tree.bind('<Double-1>',self.open_search_result)
        self.search_results=[];self.refresh_search()
    def refresh_search(self):
        if not hasattr(self,'search_tree'):return
        t=self.search_tree;t.delete(*t.get_children());self.search_results=[]
        q=self.global_query.get().strip().casefold()
        if not q:return
        def add(kind,title,detail,page,index):
            if q in (title+' '+detail).casefold():
                iid=str(len(self.search_results));self.search_results.append((page,index))
                t.insert('','end',iid=iid,values=(kind,title,detail[:180]))
        for i,a in enumerate(self.data['accounts']):add('帳號',a.get('name',''),a.get('login','')+' '+a.get('memo',''),'帳號管理',i)
        for i,c in enumerate(self.data['characters']):add('角色',c.get('name',''),' '.join(str(c.get(k,'')) for k in ('job','server','account','memo','base','joblv')),'角色資料',i)
        for i,r in enumerate(self.data['routes']):add('航點',r.get('destination',''),' '.join(str(v) for v in r.values()),'貓貓航空﹉∥',i)
        for i,n in enumerate(self.data['notes']):add('筆記',n.get('title',''),n.get('category','')+' '+n.get('body',''),'遊戲筆記',i)
        for i,x in enumerate(self.data['tables']):
            detail=x.get('category','未分類')+' '+' '.join(x.get('columns',[]))+' '+' '.join(' '.join(map(str,row)) for row in x.get('rows',[]))
            add('表格',x.get('name',''),detail,'遊戲筆記／表格',i)
    def open_search_result(self,event=None):
        i=self.selected(self.search_tree)
        if i is None:return
        page,idx=self.search_results[i]
        target='遊戲筆記' if page=='遊戲筆記／表格' else page
        self.nb.select(self.pages[target])
        tree={'帳號管理':self.accounts_tree,'角色資料':self.chars_tree,'貓貓航空﹉∥':self.air_tree,'遊戲筆記':self.library_tree,'遊戲筆記／表格':self.library_tree}[page]
        if page=='貓貓航空﹉∥':
            self.air_search.set('');self.refresh_airline()
        if page.startswith('遊戲筆記'):
            self.library_query.set('')
            self.category_list.selection_clear(0,'end');self.category_list.selection_set(0);self.refresh_notes()
            iid=('notes:' if page=='遊戲筆記' else 'tables:')+str(idx)
        else:iid=str(idx)
        if tree.exists(iid):
            tree.selection_set(iid);tree.focus(iid);tree.see(iid)
            if page.startswith('遊戲筆記'):self.open_library_item()
    def change_master_password(self):
        old=simpledialog.askstring('驗證身分','請輸入目前的主密碼：',show='●',parent=self.root)
        if old is None:return
        try:
            blob=json.loads(VAULT.read_text(encoding='utf-8'))
            old_salt=base64.b64decode(blob['salt'])
            verified=derive(old,old_salt).decrypt(blob['ciphertext'].encode())
        except (InvalidToken,ValueError,KeyError,json.JSONDecodeError):
            messagebox.showerror('驗證失敗','目前的主密碼不正確。',parent=self.root);return
        new=simpledialog.askstring('設定新主密碼','請輸入新的主密碼（至少 6 個字元）：',show='●',parent=self.root)
        if new is None:return
        if len(new)<6:
            messagebox.showerror('密碼太短','新主密碼至少需要 6 個字元。',parent=self.root);return
        if new==old:
            messagebox.showerror('密碼未變更','新密碼不可與舊密碼相同。',parent=self.root);return
        confirm=simpledialog.askstring('確認新主密碼','請再次輸入新主密碼：',show='●',parent=self.root)
        if confirm is None:return
        if new!=confirm:
            messagebox.showerror('確認失敗','兩次輸入的新密碼不同。',parent=self.root);return
        if not messagebox.askyesno('確認變更','確定更換主密碼？\n既有的舊備份仍需使用舊密碼解鎖。',parent=self.root):return
        salt=secrets.token_bytes(16)
        f=derive(new,salt)
        payload={'version':1,'salt':base64.b64encode(salt).decode(),
                 'ciphertext':f.encrypt(verified).decode()}
        tmp=VAULT.with_suffix('.change.tmp')
        try:
            with open(tmp,'w',encoding='utf-8') as fp:
                json.dump(payload,fp);fp.flush();os.fsync(fp.fileno())
            os.replace(tmp,VAULT)
            try:self.vault.snapshot()
            except OSError:pass
            self.vault.salt=salt;self.vault.fernet=f
            messagebox.showinfo('變更成功','主密碼已更新，原有資料保留。\n建議現在使用「備份加密資料」製作新備份。',parent=self.root)
        except Exception as e:
            messagebox.showerror('變更失敗','原資料未變更：'+str(e),parent=self.root)
        finally:
            try:tmp.unlink(missing_ok=True)
            except OSError:pass

    def backup(self):
        self.save()
        path=filedialog.asksaveasfilename(defaultextension='.roenc',initialfile='RO備份_'+datetime.now().strftime('%Y%m%d_%H%M')+'.roenc',filetypes=[('加密備份','*.roenc')])
        if path:
            try:shutil.copy2(VAULT,path);messagebox.showinfo('備份完成','備份已儲存。請妥善保管主密碼。')
            except Exception as e:messagebox.showerror('備份失敗',str(e))
    def restore(self):
        path=filedialog.askopenfilename(filetypes=[('加密備份','*.roenc'),('所有檔案','*.*')])
        if not path:return
        try:
            blob=json.loads(Path(path).read_text(encoding='utf-8'))
            salt=base64.b64decode(blob['salt']);cipher=blob['ciphertext']
            p=simpledialog.askstring('驗證備份','輸入此備份的主密碼：',show='●',parent=self.root)
            if not p:return
            f=derive(p,salt);data=json.loads(f.decrypt(cipher.encode()).decode('utf-8'))
            if not isinstance(data,dict) or not all(k in data for k in ('accounts','characters','routes')):raise ValueError('資料格式不符')
            if not messagebox.askyesno('重要確認','還原會覆蓋目前所有資料！\n請先備份現有資料。確定還原？'):return
            shutil.copy2(path,VAULT)
            try:self.vault.snapshot()
            except OSError:pass
            self.vault.salt=salt;self.vault.fernet=f;self.vault.data=data
            for k,v in DEFAULT.items():data.setdefault(k,copy.deepcopy(v))
            self.refresh_all();messagebox.showinfo('還原完成','資料已還原，之後請使用備份的主密碼登入。')
        except (InvalidToken,ValueError,KeyError,json.JSONDecodeError) as e:
            messagebox.showerror('還原失敗','備份主密碼錯誤或檔案無效。')
        except Exception as e:messagebox.showerror('還原失敗',str(e))

if __name__=='__main__':
    root=tk.Tk()
    try:ensure_data_dir()
    except OSError as exc:
        # 可攜版不偷偷改寫到別處：資料夾不能寫入就明確告知並結束。
        messagebox.showerror('無法寫入資料夾','可攜版需要把資料存放在程式旁邊的資料夾：\n'+str(ROOT)+'\n\n目前無法寫入（'+str(exc)+'）。\n請把整個資料夾放到可寫入的位置（例如隨身碟或桌面），不要放在 Program Files 或唯讀媒體。')
        root.destroy();sys.exit(1)
    try:App(root);root.mainloop()
    except Exception as exc:
        try:(ROOT/'error.log').write_text(traceback.format_exc(),encoding='utf-8')
        except OSError:pass
        messagebox.showerror('啟動失敗',str(exc))
