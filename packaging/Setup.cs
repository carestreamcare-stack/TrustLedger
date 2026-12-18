// SPDX-License-Identifier: MPL-2.0
// Thin offline bootstrap for the standard per-user Windows Installer package.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
[assembly: AssemblyTitle("TrustLedger Setup")]
[assembly: AssemblyVersion("0.5.6.0")]
[assembly: AssemblyFileVersion("0.5.6.0")]
internal static class Setup {
    private const string ProductCode="@PRODUCT_CODE@";
    [DllImport("msi.dll",CharSet=CharSet.Unicode)]
    private static extern int MsiQueryProductState(string product);
    [STAThread] private static int Main(string[] args) {
        bool quiet=Array.Exists(args, a => a.Equals("/quiet",StringComparison.OrdinalIgnoreCase));
        try {
            if (!quiet && MessageBox.Show("Install TrustLedger for the current user? Existing records are stored separately and will be preserved.","TrustLedger Setup",MessageBoxButtons.OKCancel)!=DialogResult.OK) return 1602;
            bool desktop=!Array.Exists(args,a => a.Equals("/no-desktop",StringComparison.OrdinalIgnoreCase));
            string folder=Path.Combine(Path.GetTempPath(),"TrustLedger-setup-"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            string package=Path.Combine(folder,"TrustLedger.msi");
            using(Stream input=Assembly.GetExecutingAssembly().GetManifestResourceStream("TrustLedger.msi"))
            using(FileStream output=new FileStream(package,FileMode.CreateNew)) { input.CopyTo(output); }
            string command="/i \""+package+"\" "+(quiet?"/qn":"/qb")+" /norestart ADDLOCAL="+(desktop?"Main,DesktopShortcut":"Main");
            // Same-product reinstall must actually replace unversioned Python
            // binaries/resources, without touching the separate personal data.
            if(MsiQueryProductState(ProductCode)==5)command+=" REINSTALL=ALL REINSTALLMODE=amus";
            foreach(string argument in args) {
                foreach(string[] setting in new[]{new[]{"/dir=","INSTALLDIR"}}) {
                    if(argument.StartsWith(setting[0],StringComparison.OrdinalIgnoreCase)) {
                        string value=Path.GetFullPath(argument.Substring(setting[0].Length));
                        if(value.Contains("\"")) throw new ArgumentException("Invalid installation path.");
                        command+=" "+setting[1]+"=\""+value+"\"";
                    }
                }
            }
            command+=" /l*v \""+Path.Combine(folder,"install.log")+"\"";
            ProcessStartInfo start=new ProcessStartInfo(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),"msiexec.exe"),command);
            start.UseShellExecute=false;
            using(Process process=Process.Start(start)) {
                process.WaitForExit();int code=process.ExitCode;
                if(!quiet) MessageBox.Show(code==0 || code==3010 ? "TrustLedger is installed. Open it from the Start Menu. User data is kept separately." : "Installation did not complete. Windows Installer code: "+code+". Log: "+folder,"TrustLedger Setup");
                return code;
            }
        } catch(Exception error) { if(!quiet)MessageBox.Show(error.Message,"TrustLedger Setup"); return 1; }
    }
}
