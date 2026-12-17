import org.springframework.ai.chat.client.ChatClient;
import org.springframework.ai.chat.messages.AssistantMessage;
import org.springframework.ai.chat.model.*;
import org.springframework.ai.chat.prompt.*;

import reactor.core.publisher.Flux;

import java.util.*;

public final class SpringPath implements Bench.Client {
    private static final ThreadLocal<Bench.Trace> current = new ThreadLocal<>();

    private static class Synthetic implements ChatModel {
        public ChatResponse call(Prompt p) {
            throw new UnsupportedOperationException();
        }

        public ChatOptions getDefaultOptions() {
            return ChatOptions.builder().build();
        }

        public Flux<ChatResponse> stream(Prompt p) {
            if (p.getInstructions().size() != 1) throw new AssertionError("prompt format");
            return current.get()
                    .generate(p.getUserMessage().getText())
                    .map(s -> new ChatResponse(List.of(new Generation(new AssistantMessage(s)))));
        }
    }

    final ChatClient client = ChatClient.create(new Synthetic());

    public SpringPath() {
        System.out.println(
                "ChatClient=" + ChatClient.class.getPackage().getImplementationVersion());
    }

    public Flux<String> stream(Bench.Trace t) {
        current.set(t);
        return client.prompt().user(t.prompt).stream().content();
    }
}
