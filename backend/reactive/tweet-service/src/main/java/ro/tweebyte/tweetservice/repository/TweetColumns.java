/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.UUID;

import io.r2dbc.spi.Row;

/**
 * Column bindings for the custom tweet queries that use DatabaseClient directly.
 *
 * @author Tweebyte contributors
 */
public class TweetColumns {
	static final TweetColumns POSTGRES = new TweetColumns();

	public Object bindId(UUID id) {
		return id;
	}

	public UUID id(Row row, String name) {
		return row.get(name, UUID.class);
	}

	public UUID[] media(Row row, String name) {
		return row.get(name, UUID[].class);
	}
}
