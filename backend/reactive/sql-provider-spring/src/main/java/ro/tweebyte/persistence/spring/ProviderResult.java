package ro.tweebyte.persistence.spring;

import java.util.List;
import java.util.function.BiFunction;
import java.util.function.Function;
import java.util.function.Predicate;
import java.util.stream.IntStream;

import io.r2dbc.spi.ColumnMetadata;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.Row;
import io.r2dbc.spi.RowMetadata;
import io.r2dbc.spi.Type;
import org.reactivestreams.Publisher;
import org.springframework.core.convert.support.DefaultConversionService;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;

record ProviderResult(QueryResult result, Predicate<Segment> filter) implements Result {
    static ProviderResult of(QueryResult result) {
        return new ProviderResult(result, segment -> true);
    }

    @Override
    public Publisher<Long> getRowsUpdated() {
        UpdateCount count = result::rowsUpdated;
        return Mono.just(count).filter(filter).map(UpdateCount::value);
    }

    @Override
    public <T> Publisher<T> map(BiFunction<Row, RowMetadata, ? extends T> mapper) {
        return rows().filter(row -> filter.test((RowSegment) () -> row))
                .map(row -> mapper.apply(row, row));
    }

    @Override
    public Result filter(Predicate<Segment> predicate) {
        return new ProviderResult(result, filter.and(predicate));
    }

    @Override
    public <T> Publisher<T> flatMap(Function<Segment, ? extends Publisher<? extends T>> mapper) {
        Flux<Segment> segments = result.columns().isEmpty()
                ? Flux.just((UpdateCount) result::rowsUpdated)
                : rows().map(row -> (RowSegment) () -> row);
        return segments.filter(filter).concatMap(mapper);
    }

    private Flux<MaterializedRow> rows() {
        return Flux.fromIterable(result.rows()).map(values -> new MaterializedRow(result.columns(), values));
    }

    private record MaterializedRow(List<String> columns, List<Object> values) implements Row, RowMetadata {
        @Override
        public <T> T get(int index, Class<T> type) {
            Object value = values.get(index);
            if (value == null || type.isInstance(value)) {
                return type.cast(value);
            }
            return DefaultConversionService.getSharedInstance().convert(value, type);
        }

        @Override
        public <T> T get(String name, Class<T> type) {
            return get(index(name), type);
        }

        @Override
        public RowMetadata getMetadata() {
            return this;
        }

        @Override
        public ColumnMetadata getColumnMetadata(int index) {
            Object value = values.get(index);
            return new Column(columns.get(index), value == null ? Object.class : value.getClass());
        }

        @Override
        public ColumnMetadata getColumnMetadata(String name) {
            return getColumnMetadata(index(name));
        }

        @Override
        public List<? extends ColumnMetadata> getColumnMetadatas() {
            return IntStream.range(0, columns.size()).mapToObj(this::getColumnMetadata).toList();
        }

        private int index(String name) {
            for (int index = 0; index < columns.size(); index++) {
                if (columns.get(index).equalsIgnoreCase(name)) {
                    return index;
                }
            }
            throw new IllegalArgumentException("Unknown SQL result column " + name);
        }
    }

    private record Column(String name, Class<?> javaType) implements ColumnMetadata, Type {
        @Override
        public String getName() {
            return name;
        }

        @Override
        public Class<?> getJavaType() {
            return javaType;
        }

        @Override
        public Type getType() {
            return this;
        }
    }
}
