# NanoHTTPD serves via reflection-free sockets; keep all app + server classes conservative
-keep class fi.iki.elonen.** { *; }
-keep class com.tuneget.app.** { *; }
-keepattributes *Annotation*,Signature,InnerClasses,EnclosingMethod
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
