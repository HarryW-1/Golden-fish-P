import java.io.*;
import java.lang.reflect.*;
import java.util.Timer;
import java.util.TimerTask;

// Compiles against Java 8 only. Android classes are provided by app_process.
// Manual runs are read-only. The explicit "form" mode additionally permits
// ACTION_SET_TEXT on a focused, bounds-matched non-password field in the vehicle app.
public final class GfReader {
    static boolean form;
    static Object focused;
    static String focusedBounds;
    static final String PACKAGE = "com.jytche.app";
    static final Class<?> RECT = type("android.graphics.Rect");
    static final Class<?> NODE = type("android.view.accessibility.AccessibilityNodeInfo");
    static Class<?> type(String name) {
        try { return Class.forName(name); }
        catch (Exception e) { throw new IllegalStateException(e); }
    }
    static Object get(Object src, String method) throws Exception {
        return src.getClass().getMethod(method).invoke(src);
    }
    static boolean flag(Object src, String method) throws Exception {
        return (Boolean)get(src, method);
    }
    static String attr(Object value) {
        if (value == null) return "";
        return value.toString().replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
            .replace("\"","&quot;").replace("\n","&#10;").replace("\r","&#13;");
    }
    static void append(Object n, StringBuilder out, int depth) throws Exception {
        if (depth > 50 || n == null || !PACKAGE.equals(String.valueOf(get(n,"getPackageName")))
              || !flag(n,"isVisibleToUser") || flag(n,"isPassword")) return;
        String cls = String.valueOf(get(n,"getClassName"));
        boolean edit = cls.endsWith("EditText");
        if (edit && !form) return;
        Object rect = RECT.newInstance();
        NODE.getMethod("getBoundsInScreen",RECT).invoke(n,rect);
        String bounds = get(rect,"toShortString").toString();
        if (form && edit && flag(n,"isFocused") && flag(n,"isEnabled") && flag(n,"isEditable")) {
            focused = n;
            focusedBounds = bounds;
        }
        out.append("<node package=\"").append(PACKAGE).append("\" bounds=\"")
            .append(bounds).append("\" scrollable=\"").append(flag(n,"isScrollable"));
        if (form) out.append("\" class=\"").append(attr(cls)).append("\" clickable=\"")
            .append(flag(n,"isClickable")).append("\" enabled=\"").append(flag(n,"isEnabled"))
            .append("\" focused=\"").append(flag(n,"isFocused")).append("\" selected=\"")
            .append(flag(n,"isSelected")).append("\" checked=\"").append(flag(n,"isChecked"));
        out
            .append("\" content-desc=\"").append(attr(get(n,"getContentDescription")))
            .append("\" text=\"").append(attr(get(n,"getText"))).append("\">");
        int count = (Integer)get(n,"getChildCount");
        for (int i=0; i<count; ++i)
            append(NODE.getMethod("getChild",int.class).invoke(n,i),out,depth+1);
        out.append("</node>");
    }
    static boolean setText(String line) throws Exception {
        String[] p = line.split("\t",-1);
        if (!form || focused == null || p.length != 3 || !p[0].equals("set")
                || !p[1].equals(focusedBounds) || !p[2].matches("[\\p{L}\\p{N} .()（）+\\-]{0,64}"))
            return false;
        Class<?> bundle = type("android.os.Bundle");
        Object args = bundle.newInstance();
        bundle.getMethod("putCharSequence",String.class,CharSequence.class).invoke(args,
            NODE.getField("ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE").get(null),p[2]);
        return (Boolean) NODE.getMethod("performAction",int.class,bundle)
            .invoke(focused,NODE.getField("ACTION_SET_TEXT").getInt(null),args);
    }
    public static void main(String[] args) throws Exception {
        form = args.length == 1 && "form".equals(args[0]);
        Timer timer = new Timer(true);
        Object session = null;
        try {
            Class<?> thread = type("android.os.HandlerThread");
            Object handler = thread.getConstructor(String.class).newInstance("GF-read");
            get(handler,"start");
            Class<?> automation = type("android.app.UiAutomation");
            session = automation.getConstructor(type("android.os.Looper"), type("android.app.IUiAutomationConnection"))
                .newInstance(get(handler,"getLooper"),type("android.app.UiAutomationConnection").newInstance());
            // FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES
            automation.getMethod("connect",int.class).invoke(session,1);
            Object config = get(session,"getServiceInfo");
            Field flags = config.getClass().getField("flags");
            flags.setInt(config, flags.getInt(config) | 2);
            automation.getMethod("setServiceInfo",config.getClass()).invoke(session, config);
            BufferedReader in = new BufferedReader(new InputStreamReader(System.in,"UTF-8"));
            while (true) {
                TimerTask expiry = new TimerTask(){ public void run(){ System.exit(0); }};
                timer.schedule(expiry,30000);
                String line = in.readLine();
                if (line == null || (!"read".equals(line) && !(form && line.startsWith("set\t")))) break;
                try { get(session,"clearCache"); } catch (NoSuchMethodException ignored) {}
                Object root = get(session,"getRootInActiveWindow");
                StringBuilder out = new StringBuilder("<hierarchy>");
                focused = null;
                append(root,out,0);
                if ("read".equals(line)) System.out.println(out.append("</hierarchy>"));
                else System.out.println("<hierarchy written=\"" + setText(line) + "\"></hierarchy>");
                System.out.flush();
                expiry.cancel();
            }
        } catch (Throwable failure) {
            failure.printStackTrace();
        } finally {
            if (session != null) try { get(session,"disconnect"); } catch (Exception ignored) {}
            System.exit(0);
        }
    }
}
