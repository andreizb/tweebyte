/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.time.Duration;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.Result;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.RowCountQuery;
import org.jooq.QueryPart;
import org.jooq.Record;
import org.jooq.ResultQuery;
import org.jooq.SQLDialect;
import org.jooq.impl.DSL;
import org.junit.jupiter.api.Test;
import org.reactivestreams.Subscriber;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class JooqGeneratedValuesTest {

    private static final String INSERT = "insert into shelves (id, title) values (?, ?)";

    private final DSLContext context = mock(DSLContext.class);

    private final Connection connection = mock(Connection.class);

    private final DSLContext mysql = DSL.using(SQLDialect.MYSQL);

    @Test
    void assignedIdReadbackCommitsBeforePublishingItsRow() {
        when(this.connection.isAutoCommit()).thenReturn(true);
        when(this.connection.beginTransaction()).thenReturn(Mono.empty());
        when(this.connection.commitTransaction()).thenReturn(Mono.empty());
        var result = result(1, 23).filter(Result.RowSegment.class::isInstance);

        StepVerifier.create(result.map((row, metadata) -> row.get("id", Integer.class)))
                .assertNext(id -> {
                    assertThat(id).isEqualTo(23);
                    verify(this.connection).commitTransaction();
                }).expectComplete().verify(Duration.ofSeconds(5));

        var order = inOrder(this.connection, this.context);
        order.verify(this.connection).beginTransaction();
        order.verify(this.context).query(eq(INSERT), any(QueryPart[].class));
        order.verify(this.context).resultQuery(eq("SELECT `id` FROM {0} WHERE {1}={2}"),
                any(QueryPart.class), any(QueryPart.class),
                argThat(part -> part instanceof Field<?> field && this.mysql.renderInlined(field).equals("23")));
        order.verify(this.connection).commitTransaction();
    }

    @Test
    void readbackDoesNotCommitWhenTheCallerOwnsTheTransaction() {
        var result = result(1, 23);

        StepVerifier.create(result.flatMap(segment -> Mono.just(((Result.RowSegment) segment).row().get(0))))
                .expectNext(23).expectComplete().verify(Duration.ofSeconds(5));
        verify(this.connection, never()).beginTransaction();
        verify(this.connection, never()).commitTransaction();
    }

    @Test
    void unexpectedInsertCountRollsBackWithoutReadingBackAnId() {
        when(this.connection.isAutoCommit()).thenReturn(true);
        when(this.connection.beginTransaction()).thenReturn(Mono.empty());
        when(this.connection.rollbackTransaction()).thenReturn(Mono.empty());
        var result = result(0, 23);

        StepVerifier.create(result.map((row, metadata) -> row.get("id", Integer.class)))
                .expectErrorMessage("Expected one inserted row for generated values").verify(Duration.ofSeconds(5));
        verify(this.connection).rollbackTransaction();
        verify(this.connection, never()).commitTransaction();
        verify(this.context, never()).resultQuery(eq("SELECT `id` FROM {0} WHERE {1}={2}"), any(QueryPart.class), any(QueryPart.class), any(QueryPart.class));
    }

    @Test
    void rejectsBatchAndNullAssignedIdBeforeRunningAnySql() {
        var statement = new JooqStatement(this.mysql,
                "insert into shelves (id, title) values (?, ?), (?, ?)", this.connection)
                .bind(0, 1).bind(1, "one").bind(2, 2).bind(3, "two").returnGeneratedValues("id");
        StepVerifier.create(statement.execute()).expectError(UnsupportedOperationException.class)
                .verify(Duration.ofSeconds(5));

        var nullKey = new JooqStatement(this.mysql, INSERT, this.connection)
                .bindNull(0, Integer.class).bind(1, "title").returnGeneratedValues("id");
        StepVerifier.create(nullKey.execute()).expectError(IllegalArgumentException.class)
                .verify(Duration.ofSeconds(5));
    }

    @SuppressWarnings("unchecked")
    private Result result(int count, int id) {
        RowCountQuery insert = mock(RowCountQuery.class);
        ResultQuery<Record> read = mock(ResultQuery.class);
        var field = DSL.field(DSL.name("id"), Integer.class);
        var record = this.mysql.newRecord(field).values(id);
        when(this.context.parser()).thenReturn(this.mysql.parser());
        when(this.context.query(eq(INSERT), any(QueryPart[].class))).thenReturn(insert);
        when(this.context.resultQuery(eq("SELECT `id` FROM {0} WHERE {1}={2}"), any(QueryPart.class), any(QueryPart.class), any(QueryPart.class))).thenReturn(read);
        when(this.context.dialect()).thenReturn(SQLDialect.MYSQL);
        org.mockito.Mockito.doAnswer(call -> {
            reactor.core.publisher.Flux.just(count).subscribe(call.<Subscriber<? super Integer>>getArgument(0));
            return null;
        }).when(insert).subscribe(org.mockito.ArgumentMatchers.<Subscriber<? super Integer>>any());
        org.mockito.Mockito.doAnswer(call -> {
            Mono.<Record>just(record).subscribe(call.<Subscriber<? super Record>>getArgument(0));
            return null;
        }).when(read).subscribe(org.mockito.ArgumentMatchers.<Subscriber<? super Record>>any());
        when(this.context.render(any(QueryPart.class))).thenAnswer(call -> this.mysql.render(call.getArgument(0)));
        return Mono.from(new JooqStatement(this.context, INSERT, this.connection)
                .bind(0, id).bind(1, "title").returnGeneratedValues("\"id\"").execute()).block(Duration.ofSeconds(5));
    }
}
