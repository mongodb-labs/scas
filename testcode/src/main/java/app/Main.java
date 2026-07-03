package app;

import java.util.List;

public final class Main {

    public static void main(String[] args) {
        Processor processor = new Processor();
        List<Worker> workers = List.of(
            new Worker1(),
            new Worker2(),
            new Worker3(),
            new Worker4(),
            new Worker5()
        );

        System.out.println("=== trace start ===");
        for (int i = 0; i < workers.size(); i++) {
            Worker w = workers.get(i);
            String trace = w.run(processor);
            System.out.println("[" + i + "] " + trace);
        }
        System.out.println("=== trace end ===");
    }
}
