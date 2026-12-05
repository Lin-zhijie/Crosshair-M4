using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

// Small helper for the .lnk files this program owns.
//
//   shortcut_tool read <link>                       prints the AppUserModelID
//   shortcut_tool set <link> <aumid>                writes the AppUserModelID
//   shortcut_tool info <link>                       prints target, args, workdir,
//                                                   icon and AppUserModelID, one per line
//   shortcut_tool write <link> <target> <args> <workdir> <icon> <name> <aumid>
//                                                   creates a shortcut with full
//                                                   AppUserModel relaunch metadata
//   shortcut_tool retarget <link> <target> <args> <workdir> <icon>
//                                                   rewrites target/args/workdir/icon
//
// Windows decides the taskbar name and icon of a running program from the
// AppUserModelID of its windows, and pinning a running window creates a
// shortcut that points at the interpreter (pythonw.exe) with no icon. Writing
// the id onto our own shortcuts, and pointing a pinned shortcut back at the
// launcher, keeps the taskbar button showing Crosshair-M4.
internal static class ShortcutTool
{
    private static readonly Guid IID_IUnknown = new Guid("00000000-0000-0000-C000-000000000046");
    private static readonly Guid IID_IPropertyStore = new Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99");
    private static readonly Guid IID_IPersistFile = new Guid("0000010b-0000-0000-C000-000000000046");
    private static readonly Guid IID_IShellLinkW = new Guid("000214f9-0000-0000-c000-000000000046");
    private static readonly Guid CLSID_ShellLink = new Guid("00021401-0000-0000-C000-000000000046");
    private static readonly Guid AUMID_FMTID = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");

    private const uint RELAUNCH_COMMAND_PID = 2;
    private const uint RELAUNCH_ICON_PID = 3;
    private const uint RELAUNCH_DISPLAY_NAME_PID = 4;
    private const uint AUMID_PID = 5;
    private const ushort VT_LPWSTR = 31;
    private const uint STGM_READ = 0x00000000;
    private const uint STGM_READWRITE = 0x00000002;
    private const uint CLSCTX_INPROC_SERVER = 1;
    private const uint COINIT_APARTMENTTHREADED = 2;

    [StructLayout(LayoutKind.Sequential)]
    private struct PROPERTYKEY
    {
        public Guid fmtid;
        public uint pid;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROPVARIANT
    {
        public ushort vt;
        public ushort wReserved1;
        public ushort wReserved2;
        public ushort wReserved3;
        public IntPtr pwszVal;
        public IntPtr pad;
    }

    [ComImport, Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PROPERTYKEY key);
        void GetValue(ref PROPERTYKEY key, out PROPVARIANT value);
        void SetValue(ref PROPERTYKEY key, ref PROPVARIANT value);
        void Commit();
    }

    [ComImport, Guid("0000010b-0000-0000-C000-000000000046"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPersistFile
    {
        void GetClassID(out Guid classId);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string fileName, uint mode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string fileName,
                  [MarshalAs(UnmanagedType.Bool)] bool remember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string fileName);
        void GetCurFileName([MarshalAs(UnmanagedType.LPWStr)] out string fileName);
    }

    [ComImport, Guid("000214f9-0000-0000-c000-000000000046"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int length, IntPtr findData, uint flags);
        void GetIDList(out IntPtr idList);
        void SetIDList(IntPtr idList);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int length);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int length);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int length);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
        void GetHotkey(out short hotkey);
        void SetHotkey(short hotkey);
        void GetShowCmd(out int showCmd);
        void SetShowCmd(int showCmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder iconPath, int length, out int iconIndex);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string iconPath, int iconIndex);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string relativePath, uint reserved);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }

    [DllImport("ole32.dll")]
    private static extern int CoInitializeEx(IntPtr reserved, uint flags);

    [DllImport("ole32.dll")]
    private static extern int CoCreateInstance(ref Guid clsid, IntPtr outer, uint context,
                                              ref Guid iid, out IntPtr instance);

    [DllImport("ole32.dll")]
    private static extern void CoTaskMemFree(IntPtr pointer);

    private static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            return 2;
        }

        string command = args[0];
        string linkPath = args[1];
        CoInitializeEx(IntPtr.Zero, COINIT_APARTMENTTHREADED);

        IntPtr instance;
        Guid clsid = CLSID_ShellLink;
        Guid unknown = IID_IUnknown;
        if (CoCreateInstance(ref clsid, IntPtr.Zero, CLSCTX_INPROC_SERVER, ref unknown, out instance) != 0
            || instance == IntPtr.Zero)
        {
            return 3;
        }

        try
        {
            IntPtr persistPointer;
            Guid persistId = IID_IPersistFile;
            if (Marshal.QueryInterface(instance, ref persistId, out persistPointer) != 0)
            {
                return 4;
            }
            IPersistFile persist = (IPersistFile)Marshal.GetObjectForIUnknown(persistPointer);

            IntPtr storePointer;
            Guid storeId = IID_IPropertyStore;
            if (Marshal.QueryInterface(instance, ref storeId, out storePointer) != 0)
            {
                return 5;
            }
            IPropertyStore store = (IPropertyStore)Marshal.GetObjectForIUnknown(storePointer);

            if (command == "read")
            {
                persist.Load(linkPath, STGM_READ);
                PROPERTYKEY key = new PROPERTYKEY();
                key.fmtid = AUMID_FMTID;
                key.pid = AUMID_PID;
                PROPVARIANT value;
                store.GetValue(ref key, out value);
                if (value.vt == VT_LPWSTR && value.pwszVal != IntPtr.Zero)
                {
                    Console.WriteLine(Marshal.PtrToStringUni(value.pwszVal));
                }
                return 0;
            }

            if (command == "set" && args.Length >= 3)
            {
                persist.Load(linkPath, STGM_READWRITE);
                WriteString(store, AUMID_PID, args[2]);
                persist.Save(null, true);
                return 0;
            }

            if (command == "write" && args.Length >= 8)
            {
                IntPtr linkPointer;
                Guid linkId = IID_IShellLinkW;
                if (Marshal.QueryInterface(instance, ref linkId, out linkPointer) != 0)
                {
                    return 6;
                }
                IShellLinkW link = (IShellLinkW)Marshal.GetObjectForIUnknown(linkPointer);
                link.SetPath(args[2]);
                link.SetArguments(args[3]);
                link.SetWorkingDirectory(args[4]);
                link.SetIconLocation(args[5], 0);
                link.SetDescription(args[6]);
                WriteString(store, RELAUNCH_COMMAND_PID, Quote(args[2]));
                WriteString(store, RELAUNCH_ICON_PID, args[5] + ",0");
                WriteString(store, RELAUNCH_DISPLAY_NAME_PID, args[6]);
                WriteString(store, AUMID_PID, args[7]);
                persist.Save(linkPath, true);
                return 0;
            }

            if (command == "info")
            {
                persist.Load(linkPath, STGM_READ);
                IntPtr infoLinkPointer;
                Guid infoLinkId = IID_IShellLinkW;
                if (Marshal.QueryInterface(instance, ref infoLinkId, out infoLinkPointer) != 0)
                {
                    return 6;
                }
                IShellLinkW infoLink = (IShellLinkW)Marshal.GetObjectForIUnknown(infoLinkPointer);
                StringBuilder buffer = new StringBuilder(1024);

                buffer.Length = 0;
                infoLink.GetPath(buffer, buffer.Capacity, IntPtr.Zero, 0);
                Console.WriteLine(buffer.ToString());

                buffer.Length = 0;
                infoLink.GetArguments(buffer, buffer.Capacity);
                Console.WriteLine(buffer.ToString());

                buffer.Length = 0;
                infoLink.GetWorkingDirectory(buffer, buffer.Capacity);
                Console.WriteLine(buffer.ToString());

                buffer.Length = 0;
                int iconIndex;
                infoLink.GetIconLocation(buffer, buffer.Capacity, out iconIndex);
                Console.WriteLine(buffer.ToString());

                PROPERTYKEY key = new PROPERTYKEY();
                key.fmtid = AUMID_FMTID;
                key.pid = AUMID_PID;
                PROPVARIANT value;
                store.GetValue(ref key, out value);
                if (value.vt == VT_LPWSTR && value.pwszVal != IntPtr.Zero)
                {
                    Console.WriteLine(Marshal.PtrToStringUni(value.pwszVal));
                }
                else
                {
                    Console.WriteLine(string.Empty);
                }
                return 0;
            }

            if (command == "retarget" && args.Length >= 6)
            {
                IntPtr linkPointer;
                Guid linkId = IID_IShellLinkW;
                if (Marshal.QueryInterface(instance, ref linkId, out linkPointer) != 0)
                {
                    return 6;
                }
                IShellLinkW link = (IShellLinkW)Marshal.GetObjectForIUnknown(linkPointer);
                link.SetPath(args[2]);
                link.SetArguments(args[3]);
                link.SetWorkingDirectory(args[4]);
                link.SetIconLocation(args[5], 0);
                link.SetDescription("Crosshair-M4");
                persist.Save(linkPath, true);
                return 0;
            }

            return 2;
        }
        catch (Exception)
        {
            return 7;
        }
        finally
        {
            Marshal.Release(instance);
        }
    }

    private static void WriteString(IPropertyStore store, uint pid, string text)
    {
        PROPERTYKEY key = new PROPERTYKEY();
        key.fmtid = AUMID_FMTID;
        key.pid = pid;
        PROPVARIANT value = new PROPVARIANT();
        value.vt = VT_LPWSTR;
        value.pwszVal = Marshal.StringToCoTaskMemUni(text);
        try
        {
            store.SetValue(ref key, ref value);
            store.Commit();
        }
        finally
        {
            CoTaskMemFree(value.pwszVal);
        }
    }

    private static string Quote(string value)
    {
        return value.IndexOf(' ') >= 0 ? "\"" + value + "\"" : value;
    }
}
