/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import java.nio.ByteBuffer;
import java.time.LocalDateTime;
import java.util.Collection;
import java.util.UUID;

import com.fasterxml.jackson.annotation.JsonProperty;
import io.micronaut.context.annotation.Requires;
import io.micronaut.core.convert.ConversionContext;
import io.micronaut.data.annotation.Id;
import io.micronaut.data.annotation.MappedEntity;
import io.micronaut.data.annotation.MappedProperty;
import io.micronaut.data.annotation.Query;
import io.micronaut.data.model.DataType;
import io.micronaut.data.model.query.builder.sql.Dialect;
import io.micronaut.data.model.runtime.convert.AttributeConverter;
import jakarta.inject.Singleton;
import io.micronaut.data.r2dbc.annotation.R2dbcRepository;
import io.micronaut.data.repository.GenericRepository;
import io.micronaut.serde.annotation.Serdeable;
import io.micronaut.transaction.annotation.Transactional;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

interface UserRows<R extends UserRows.View> extends GenericRepository<R, UUID> {
    @Serdeable
    record Summary(UUID id, @JsonProperty("user_name") String userName, @JsonProperty("is_private") boolean isPrivate,
                   @JsonProperty("created_at") LocalDateTime createdAt) {}

    interface View {
        Summary summary();
    }

    @MappedEntity(value = "users", escape = false)
    record NativeRow(@Id UUID id, @MappedProperty("user_name") String userName, @MappedProperty("is_private") boolean isPrivate,
                     @MappedProperty("created_at") LocalDateTime createdAt) implements View {
        public Summary summary() { return new Summary(id, userName, isPrivate, createdAt); }
    }

    @MappedEntity(value = "users", escape = false)
    record BinaryRow(@Id @MappedProperty(type = DataType.BYTE_ARRAY, converter = BinaryUuid.class) UUID id, @MappedProperty("user_name") String userName, @MappedProperty("is_private") boolean isPrivate,
                     @MappedProperty("created_at") LocalDateTime createdAt) implements View {
        public Summary summary() {
            return new Summary(id, userName, isPrivate, createdAt);
        }
    }

    @Singleton
    final class BinaryUuid implements AttributeConverter<UUID, byte[]> {
        @Override
        public byte[] convertToPersistedValue(UUID value, ConversionContext context) {
            return ByteBuffer.allocate(16).putLong(value.getMostSignificantBits()).putLong(value.getLeastSignificantBits()).array();
        }

        @Override
        public UUID convertToEntityValue(byte[] bytes, ConversionContext context) {
            if (bytes.length != 16) throw new IllegalArgumentException("Expected a 16-byte user identifier");
            ByteBuffer key = ByteBuffer.wrap(bytes);
            return new UUID(key.getLong(), key.getLong());
        }
    }

    Mono<R> findById(UUID id);
    Mono<R> findByUserName(String userName);
    Flux<R> findByIdIn(Collection<UUID> ids);

    @Query("""
            SELECT p.id,p.user_name,p.is_private,p.created_at FROM (
                SELECT u.id,u.user_name,u.is_private,u.created_at,ROW_NUMBER() OVER (ORDER BY u.id) AS page_row
                FROM users u WHERE LOWER(u.user_name) LIKE LOWER(:pattern)
            ) p WHERE p.page_row > :startRow AND p.page_row <= :endRow ORDER BY p.page_row
            """)
    Flux<R> search(String pattern, long startRow, long endRow);

    Mono<Long> update(@Id UUID id, String userName);

    @R2dbcRepository(dialect = Dialect.POSTGRES)
    @Requires(property = "tweebyte.repository-dialect", value = "POSTGRES")
    interface Postgres extends UserRows<NativeRow> {}

    @R2dbcRepository(dialect = Dialect.SQL_SERVER)
    @Requires(property = "tweebyte.repository-dialect", value = "SQL_SERVER")
    interface SqlServer extends UserRows<NativeRow> {}

    @R2dbcRepository(dialect = Dialect.MYSQL)
    @Requires(property = "tweebyte.repository-dialect", value = "MYSQL")
    interface InnoDb extends UserRows<BinaryRow> {}

    @R2dbcRepository(dialect = Dialect.ORACLE)
    @Requires(property = "tweebyte.repository-dialect", value = "ORACLE")
    // End the Oracle snapshot before a pooled connection serves another request.
    @Transactional
    interface Oracle extends UserRows<BinaryRow> {}
}
