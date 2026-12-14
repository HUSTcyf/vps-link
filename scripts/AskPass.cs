// Compiled by Windows PowerShell on demand. OpenSSH passes its prompt as argv.
// No default file, no credentials in command lines, no disk writes or logs.
using System;
using System.Security.Cryptography;
using System.Text;
using System.IO;

public static class VpsLinkAskPass {
    public static int Main(string[] args) {
        byte[] buffer = null;
        byte[] output = null;
        try {
            string sealedHex = Environment.GetEnvironmentVariable("VPS_LINK_SEALED");
            if (String.IsNullOrEmpty(sealedHex) || args.Length == 0 ||
                !String.Join(" ", args).TrimEnd().EndsWith("password:", StringComparison.OrdinalIgnoreCase) ||
                !String.IsNullOrEmpty(Environment.GetEnvironmentVariable("SSH_ASKPASS_PROMPT")) ||
                !Console.IsOutputRedirected) return 1;
            var blob = new byte[sealedHex.Length / 2];
            for (int i=0; i<blob.Length; ++i) blob[i] = Convert.ToByte(sealedHex.Substring(2*i,2),16);
            buffer = ProtectedData.Unprotect(blob, null, DataProtectionScope.CurrentUser);
            output = Encoding.Convert(Encoding.Unicode, new UTF8Encoding(false,true), buffer);
            if (output.Length == 0 || Array.IndexOf(output,(byte)0) >= 0 ||
                Array.IndexOf(output,(byte)13) >= 0 || Array.IndexOf(output,(byte)10) >= 0) return 1;
            Stream pipe = Console.OpenStandardOutput();
            pipe.Write(output,0,output.Length);
            pipe.WriteByte(10);
            pipe.Flush();
            return 0;
        } catch { return 1; }
        finally {
            if (buffer != null) Array.Clear(buffer,0,buffer.Length);
            if (output != null) Array.Clear(output,0,output.Length);
        }
    }
}
