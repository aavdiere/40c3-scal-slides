// Electron: open the given URL in a hidden window until the page reports DONE or ERR in its title.
const {app,BrowserWindow}=require('electron');const url=process.argv.pop();
app.setPath('userData',require('path').join(__dirname,'eud-'+process.pid));app.commandLine.appendSwitch('ignore-gpu-blocklist');
app.whenReady().then(async()=>{const b=new BrowserWindow({show:false,width:800,height:600,webPreferences:{offscreen:true,backgroundThrottling:false}});
b.loadURL(url);const t0=Date.now();setInterval(()=>{const t=b.webContents.getTitle();if(/^(DONE|ERR)/.test(t)||Date.now()-t0>500000){console.log(t);app.exit()}},300)});
