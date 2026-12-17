import static org.objectweb.asm.Opcodes.*;

import org.objectweb.asm.*;

import java.lang.instrument.*;
import java.security.*;

/** Observe the stock call site or substitute only its scheduler factory at class load. */
public final class Delivery implements ClassFileTransformer {
    public static void premain(String arg, Instrumentation i) {
        i.addTransformer(new Delivery());
    }

    public byte[] transform(ClassLoader l, String n, Class<?> k, ProtectionDomain d, byte[] buf) {
        if (!"org/springframework/ai/chat/client/advisor/ChatModelStreamAdvisor".equals(n))
            return null;
        boolean inline = Boolean.getBoolean("inline");
        var r = new ClassReader(buf);
        var w = new ClassWriter(r, 0);
        int[] hits = {0};
        r.accept(
                new ClassVisitor(ASM9, w) {
                    public MethodVisitor visitMethod(
                            int a, String name, String desc, String s, String[] e) {
                        var base = super.visitMethod(a, name, desc, s, e);
                        if (!"adviseStream".equals(name)) return base;
                        return new MethodVisitor(ASM9, base) {
                            public void visitMethodInsn(
                                    int op, String owner, String method, String sig, boolean itf) {
                                if (op == INVOKESTATIC
                                        && owner.equals("reactor/core/scheduler/Schedulers")
                                        && method.equals("boundedElastic")
                                        && sig.equals("()Lreactor/core/scheduler/Scheduler;")) {
                                    hits[0]++;
                                    if (inline) method = "immediate";
                                }
                                super.visitMethodInsn(op, owner, method, sig, itf);
                            }
                        };
                    }
                },
                0);
        if (hits[0] != 1) throw new AssertionError();
        System.setProperty("advisorVerified", "true");
        return inline ? w.toByteArray() : null;
    }
}
