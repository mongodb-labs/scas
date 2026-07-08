(float, float) create_complex(float a, float b) {
    return (a, b);
}

((float, float), Dictionary<string, string>) func(float a, float b) {
    string timestamp = GetTimestamp(DateTime.Now);
    var c = (create_complex(a, b),
             new Dictionary<string, string>(){{"time", timestamp}});
    return c;
}

void process(float a, float b, float k) {
    var c = func(a, b);
    Console.WriteLine($"{c.Item1.Item1} {c.Item1.Item2}");
    float norm = compute_norm(c.Item1.Item1, c.Item1.Item2);
    Console.WriteLine($"{norm * k} at {c.Item2["time"]}");
}
