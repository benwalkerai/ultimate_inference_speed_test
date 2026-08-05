class BenchmarkResult(db.Model):

    id = db.Column(db.Integer, primary_key=True)

    endpoint_name = db.Column(db.String(100))
    endpoint_url = db.Column(db.String(500))

    model_name = db.Column(db.String(100))

    prompt = db.Column(db.Text)

    ttft_ms = db.Column(db.Float)

    latency_ms = db.Column(db.Float)

    tokens_generated = db.Column(db.Integer)

    tokens_per_second = db.Column(db.Float)

    input_tokens = db.Column(db.Integer)

    output_tokens = db.Column(db.Integer)

    success = db.Column(db.Boolean)

    created_at = db.Column(db.DateTime)